#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Next.js dev-server adapter for the runtime smoke gate.

Exported interface:
    run(changed_files: list[str], workdir: Path) -> dict

Return envelope shape:
    {
        "status": "pass" | "fail" | "skipped",
        "adapter": "nextjs",
        "checked_routes": [...],
        "findings": [{"route": ..., "http_status": ..., "render_status": ..., "finding": ...}]
    }

Stdlib only — no third-party dependencies.
"""
from __future__ import annotations

import json
import os
import re
import signal
import socket
import threading
import subprocess
import sys
import time
import urllib.request
import urllib.error
from pathlib import Path
from typing import Any

ADAPTER_NAME = "nextjs"
BOOT_TIMEOUT_SECONDS = 30
TOTAL_TIMEOUT_SECONDS = 60
ROUTE_REQUEST_TIMEOUT_SECONDS = 10


def _load_package_json(workdir: Path) -> dict:
    pkg = workdir / "package.json"
    if not pkg.exists():
        return {}
    try:
        return json.loads(pkg.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def _has_next_dependency(pkg: dict) -> bool:
    deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
    return "next" in deps


def _find_free_port() -> int:
    """Find a free TCP port on 127.0.0.1 by binding to port 0."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _map_files_to_routes(changed_files: list[str]) -> list[str]:
    """Map changed file paths to HTTP routes that should be smoke-tested."""
    routes: list[str] = []
    for f in changed_files:
        # Normalize separators
        f_norm = f.replace("\\", "/")

        # App Router: app/**/page.{tsx,jsx,ts,js}
        m = re.match(r"^app/(.+)/page\.[tj]sx?$", f_norm)
        if m:
            path_segment = m.group(1)
            # Strip dynamic segment brackets for a rough route guess
            route = "/" + path_segment
            routes.append(route)
            continue

        # App Router root page: app/page.{tsx,jsx,ts,js}
        m = re.match(r"^app/page\.[tj]sx?$", f_norm)
        if m:
            routes.append("/")
            continue

        # App Router: app/**/layout.{tsx,jsx,ts,js} — affects all children; smoke root
        m = re.match(r"^app/(.+)/layout\.[tj]sx?$", f_norm)
        if m:
            path_segment = m.group(1)
            routes.append("/" + path_segment)
            continue

        # App Router root layout
        m = re.match(r"^app/layout\.[tj]sx?$", f_norm)
        if m:
            routes.append("/")
            continue

        # App Router API: app/**/route.{ts,js}
        m = re.match(r"^app/(.+)/route\.[tj]s$", f_norm)
        if m:
            path_segment = m.group(1)
            routes.append("/" + path_segment)
            continue

        # Pages Router: pages/**/*.{tsx,jsx,ts,js} — but NOT pages/api/
        m = re.match(r"^pages/(?!api/)(.+)\.[tj]sx?$", f_norm)
        if m:
            path_segment = m.group(1)
            # pages/index -> /
            if path_segment == "index":
                routes.append("/")
            else:
                # pages/foo/bar -> /foo/bar
                routes.append("/" + path_segment)
            continue

    # Deduplicate while preserving order
    seen: set[str] = set()
    unique: list[str] = []
    for r in routes:
        if r not in seen:
            seen.add(r)
            unique.append(r)
    return unique


def _existing_server(workdir: Path, changed_files: list[str]) -> tuple[int, int] | None:
    """Treat the Next dev lock as a hint. Never send probes to an arbitrary port."""
    lock = workdir / ".next/dev/lock"
    if not lock.exists() or os.name != "posix":
        return None
    try:
        if lock.is_symlink() or not lock.is_file() or lock.stat().st_size > 4096:
            return None
        data = json.loads(lock.read_text())
        pid, port = data["pid"], data["port"]
        if type(pid) is not int or pid <= 1 or type(port) is not int or not 0 < port <= 65535:
            return None

        def inspect(*args: str) -> str:
            return subprocess.check_output(args, text=True, timeout=2, stderr=subprocess.DEVNULL).strip()

        if inspect("ps", "-p", str(pid), "-o", "comm=").split(" ")[0] != "next-server":
            return None
        query = ("lsof", "-nP", "-a", "-p", str(pid), "-u", str(os.getuid()))
        cwd = inspect(*query, "-d", "cwd", "-Fn").splitlines()
        listener = inspect(*query, f"-iTCP:{port}", "-sTCP:LISTEN", "-Fn").splitlines()
        if f"n{workdir.resolve()}" in cwd and any(
            line in listener for line in (f"n127.0.0.1:{port}", f"n*:{port}")
        ):
            startup = ("next.config.", ".env", "server.", "package.json", "package-lock.",
                       "yarn.lock", "pnpm-lock.", "bun.lock", "instrumentation.")
            if any(Path(f).name.startswith(startup) for f in changed_files):
                raise RuntimeError("restart required for server inputs; preserve the existing server")
            return pid, port
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        pass
    return None


def _stop_owned(proc: subprocess.Popen) -> None:
    """Only signal the private session we created, including npm child processes."""
    if os.name == "posix":
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    elif proc.poll() is None:
        proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            proc.kill()
        proc.wait()


def _wait_for_server(proc: subprocess.Popen, port: int, deadline: float,
                     hydration: threading.Event) -> bool:
    """Wake on readiness output or exit. Probe TCP for wrappers without a signal."""
    wake = threading.Event()

    def drain() -> None:
        with proc.stdout as stream:
            for line in stream:
                if b"hydration" in line.lower():
                    hydration.set()
                if b"ready" in line.lower():
                    wake.set()
        wake.set()

    threading.Thread(target=drain, daemon=True).start()
    delay = 0.05
    while proc.poll() is None and time.monotonic() < deadline:
        wake.wait(max(0, min(delay, deadline - time.monotonic())))
        wake.clear()
        if proc.poll() is not None:
            break
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return True
        except OSError:
            delay = min(delay * 2, 1.0)
    return False


def _check_route(base_url: str, route: str) -> dict[str, Any]:
    """GET a single route and evaluate the response for error markers."""
    url = base_url + route
    finding: dict[str, Any] = {
        "route": route,
        "http_status": None,
        "render_status": "pass",
        "finding": None,
    }
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "build-loop-smoke/1.0"})
        with urllib.request.urlopen(req, timeout=ROUTE_REQUEST_TIMEOUT_SECONDS) as resp:
            body = resp.read(1024 * 512).decode("utf-8", errors="replace")
            status = resp.status
    except urllib.error.HTTPError as e:
        finding["http_status"] = e.code
        if e.code == 404 or e.code >= 500:
            finding["render_status"] = "fail"
            finding["finding"] = f"HTTP {e.code} response"
        return finding
    except (urllib.error.URLError, OSError) as e:
        finding["http_status"] = 0
        finding["render_status"] = "fail"
        finding["finding"] = f"Request error: {e}"
        return finding

    finding["http_status"] = status

    if status == 404 or status >= 500:
        finding["render_status"] = "fail"
        finding["finding"] = f"HTTP {status}"
        return finding

    # Check for Next.js error overlay markers in the body
    if "Application error" in body:
        finding["render_status"] = "fail"
        finding["finding"] = "Body contains 'Application error'"
        return finding

    # Check __NEXT_DATA__ for an err key (Next.js injects this for 500-class render errors)
    next_data_match = re.search(r"<script[^>]+id=['\"]__NEXT_DATA__['\"][^>]*>(.*?)</script>",
                                body, re.DOTALL)
    if next_data_match:
        try:
            next_data = json.loads(next_data_match.group(1))
            if next_data.get("err"):
                finding["render_status"] = "fail"
                finding["finding"] = "__NEXT_DATA__ contains err field"
                return finding
        except (json.JSONDecodeError, AttributeError):
            pass

    return finding


def run(changed_files: list[str], workdir: Path) -> dict:
    """Run Next.js dev-server smoke against changed routes.

    Returns envelope:
        {
            "status": "pass" | "fail" | "skipped",
            "adapter": "nextjs",
            "checked_routes": [...],
            "findings": [{"route", "http_status", "render_status", "finding"}]
        }
    """
    start_time = time.monotonic()
    workdir = Path(workdir)

    # 1. Detect Next.js
    pkg = _load_package_json(workdir)
    if not _has_next_dependency(pkg):
        return {
            "status": "skipped",
            "adapter": ADAPTER_NAME,
            "reason": "next not in dependencies",
            "checked_routes": [],
            "findings": [],
        }

    # 2. Map changed files to routes
    routes = _map_files_to_routes(changed_files)
    if not routes:
        return {
            "status": "skipped",
            "adapter": ADAPTER_NAME,
            "reason": "no_renderable_routes_in_changed_set",
            "checked_routes": [],
            "findings": [],
        }

    # Borrow a verified dev server or start one for this probe. The bind/release/Popen
    #    sequence has a small TOCTOU window; on busy hosts another process
    #    can claim the port between _find_free_port() and Popen. Retry up
    #    to 3 times with a fresh port if the dev server dies before boot.
    scripts = pkg.get("scripts", {})

    proc: subprocess.Popen | None = None
    findings: list[dict] = []
    port = -1
    base_url = ""

    try:
        boot_deadline = time.monotonic() + BOOT_TIMEOUT_SECONDS
        total_deadline = start_time + TOTAL_TIMEOUT_SECONDS

        borrowed = _existing_server(workdir, changed_files)
        hydration = threading.Event()
        ready = borrowed is not None
        if borrowed:
            base_url = f"http://127.0.0.1:{borrowed[1]}"
        attempts = 0 if borrowed else 3
        for _ in range(attempts):
            port = _find_free_port()
            base_url = f"http://127.0.0.1:{port}"
            cmd = (
                ["npm", "run", "dev", "--", "--port", str(port)]
                if "dev" in scripts
                else ["npx", "next", "dev", "--port", str(port)]
            )
            proc = subprocess.Popen(
                cmd,
                cwd=str(workdir),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            ready = _wait_for_server(proc, port, min(boot_deadline, total_deadline), hydration)
            if ready:
                break
            # Boot failed — kill cleanly and decide whether to retry. Retry
            # is meaningful only when we still have boot-deadline budget AND
            # the process exited (vs. hung). A hung process means something
            # other than port-in-use, so don't retry.
            hung = proc.poll() is None
            _stop_owned(proc)
            proc = None
            if hung:
                break
            if time.monotonic() >= boot_deadline:
                break

        if not ready:
            return {
                "status": "fail",
                "adapter": ADAPTER_NAME,
                "reason": "dev_server_timeout",
                "checked_routes": routes,
                "findings": [],
            }

        # 4c-4e. Check each route
        for route in routes:
            if time.monotonic() >= total_deadline:
                findings.append({
                    "route": route,
                    "http_status": None,
                    "render_status": "fail",
                    "finding": "adapter_timeout — ran out of wall-clock budget",
                })
                continue

            finding = _check_route(base_url, route)

            if hydration.is_set() and finding["render_status"] != "fail":
                finding["render_status"] = "fail"
                finding["finding"] = "Hydration mismatch detected in server output"
            hydration.clear()
            findings.append(finding)

        # Check total wall-clock
        if time.monotonic() >= total_deadline:
            return {
                "status": "fail",
                "adapter": ADAPTER_NAME,
                "reason": "adapter_timeout",
                "checked_routes": routes,
                "findings": findings,
            }

        if borrowed and _existing_server(workdir, changed_files) != borrowed:
            raise RuntimeError("dev server changed during smoke")
        # 4g. Evaluate overall status
        any_fail = any(f["render_status"] == "fail" for f in findings)
        return {
            "status": "fail" if any_fail else "pass",
            "server": "borrowed" if borrowed else "owned",
            "server_output_checked": not borrowed,
            "adapter": ADAPTER_NAME,
            "checked_routes": routes,
            "findings": findings,
        }

    except Exception as exc:  # noqa: BLE001
        return {
            "status": "fail",
            "adapter": ADAPTER_NAME,
            "reason": f"adapter_error: {exc}",
            "checked_routes": routes,
            "findings": findings,
        }
    finally:
        if proc is not None:
            _stop_owned(proc)
