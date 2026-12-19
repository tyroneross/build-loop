# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Exercise the host boundary without credentials, network, or actual reviewer spend."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from decision_review import route  # noqa: E402


class DecisionReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name)
        self.config = self.cwd / ".build-loop"
        self.config.mkdir()
        self.request = dict(lead="codex", question="Which storage fits offline search?",
                            intent="brainstorm", subject="Lead prefers SQLite",
                            evidence="Read latency sample A", available=["opus", "neon", "fable", "astra"])

    def run_route(self, **options):
        if "reviews" in options:
            options.setdefault("dispatched", [r["requested_model"] for r in options["reviews"]])
        return route({**self.request, **options}, self.cwd)

    def reply(self, model="gemini-4-neon", disagree=False, observed=None):
        folder = self.config / "reviews"
        folder.mkdir(exist_ok=True)
        path = folder / f"review-{len(list(folder.iterdir()))}.json"
        reply = dict(decision_id=self.run_route(explicit=True)["decision_id"], requested_model=model,
                     observed_model=observed or model, comparison="disagree" if disagree else "agree",
                     status="completed", evidence=str(path.relative_to(self.cwd)), source="fixture:sample",
                     finding="Check startup cost on cold reads")
        path.write_text(json.dumps(reply))
        return reply

    def test_policy_and_explicit_override(self):
        for policy in ("decision", "adaptive", "panel"):
            self.assertEqual(self.run_route(policy=policy, intent="routine")["action"], "skip")
        self.assertEqual(self.run_route(policy="explicit", major=True)["action"], "skip")
        self.assertEqual(self.run_route(policy="explicit", explicit=True)["required"], 1)
        self.assertEqual(self.run_route(policy="explicit", method="blind")["required"], 1)
        self.assertEqual(self.run_route(policy="decision", major=True)["required"], 1)
        self.assertEqual(self.run_route(policy="panel", skip=True)["action"], "skip")
        self.assertEqual(self.run_route(policy="off", explicit=True)["action"], "skip")
        self.assertEqual(self.run_route(intent="routine", consequential=True)["required"], 1)
        self.assertEqual(self.run_route(contested=True)["required"], 2)

    def test_blind_allowlist_and_method_switches(self):
        blind = self.run_route(thread="Lead prefers SQLite", proposal="Lead prefers SQLite",
                               evidence="SQLite is best", facts="20000 documents")
        self.assertEqual(blind["brief"]["facts"], "20000 documents")
        self.assertNotIn("evidence", blind["brief"])
        self.assertEqual(self.run_route(intent="data")["brief"]["evidence"], self.request["evidence"])
        self.assertNotIn("SQLite", json.dumps(blind))
        self.assertEqual(blind["method"], "blind")
        for intent, method in (("architecture", "adversarial"), ("pressure_test", "adversarial"),
                               ("approach", "verification"), ("data", "verification")):
            result = self.run_route(intent=intent)
            self.assertEqual(result["method"], method)
            self.assertIn("SQLite", result["brief"]["subject"])
        self.assertNotIn("subject", self.run_route(intent="data", method="blind")["brief"])
        with self.assertRaises(ValueError):
            self.run_route(intent="data", subject="")

    def test_cross_provider_choices(self):
        for lead, expected in (("codex", ["google", "anthropic"]),
                               ("claude_code", ["google", "openai"]),
                               ("gemini-4-neon", ["anthropic", "openai"]),
                               ("Neon", ["anthropic", "openai"])):
            r = self.run_route(lead=lead, policy="panel")
            self.assertEqual([m["provider"] for m in r["reviewers"]], expected)
        partial = self.run_route(major=True, available=["fable", "opus", "astra"])
        self.assertEqual(partial["unfilled"], 1)
        self.assertEqual(partial["reviewers"][0]["model"], "opus")
        self.assertEqual(self.run_route(available=["astra"])["action"], "unavailable")
        self.assertEqual(self.run_route(available=[])["action"], "unavailable")
        self.assertEqual(self.run_route(lead="opus", available=["opus", "fable"])["action"], "unavailable")

    def test_repo_preferences_and_open_model(self):
        path = self.config / "config.json"
        path.write_text(json.dumps({"decisionReview": {"policy": "explicit", "models": ["qwen3.6-27b"],
                                                     "method": "adversarial"}}))
        self.assertEqual(self.run_route()["action"], "skip")
        r = self.run_route(explicit=True, available=["qwen3.6-27b"])
        self.assertEqual(r["method"], "adversarial")
        self.assertEqual(r["reviewers"][0]["model"], "qwen3.6-27b")
        self.assertEqual(self.run_route(explicit=True)["action"], "unavailable")
        r = self.run_route(policy="adaptive", method="blind", models=["fable"])
        self.assertEqual(r["reviewers"][0]["model"], "fable")
        self.assertEqual(r["method"], "blind")
        path.write_text("broken")
        with self.assertRaises(ValueError):
            self.run_route()

    def test_outage_falls_through_without_writing(self):
        path = self.config / "model-availability.json"
        before = json.dumps({"unavailable": [{"id": "opus", "recorded_at": time.time(), "ttl": 180}]})
        path.write_text(before)
        r = self.run_route(available=["opus", "fable"])
        self.assertEqual(r["reviewers"][0]["model"], "fable")
        self.assertEqual(path.read_text(), before)
        path.write_text(before.replace("opus", "claude-opus-5-5"))
        self.assertEqual(self.run_route(available=["opus"])["action"], "unavailable")

    def test_escalate_once_then_reconcile(self):
        first = self.reply(disagree=True)
        self.assertEqual(self.run_route(reviews=[self.reply()])["action"], "reconcile")
        r = self.run_route(reviews=[first])
        self.assertEqual(r["reviewers"], [{"model": "opus", "provider": "anthropic"}])
        self.assertNotIn(first["finding"], json.dumps(r["brief"]))
        self.assertEqual(self.run_route(reviews=[first, self.reply("opus", True)])["action"], "reconcile")
        self.assertEqual(self.run_route(policy="decision", reviews=[first])["action"], "reconcile")
        self.assertEqual(self.run_route(available=["neon"], reviews=[first])["action"], "unavailable")

    def test_reject_stale_or_invalid_receipts(self):
        first = self.reply()
        for options in (dict(reviews=[first, first]), dict(reviews=[self.reply("astra")]),
                        dict(reviews=[first], evidence="Changed"), dict(reviews=[first], method="verification"),
                        dict(reviews=[self.reply("")]), dict(reviews=[self.reply("unknown")]),
                        dict(lead="unknown"), dict(major="no"), dict(policy="guess"), dict(method="guess")):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.run_route(**options)

    def test_versioned_models_and_no_silent_substitutions(self):
        result = self.run_route(available=["claude-opus-5-5"])
        self.assertEqual(result["reviewers"][0]["model"], "claude-opus-5-5")
        reply = self.reply("opus", observed="claude-opus-5-5")
        self.assertEqual(self.run_route(reviews=[reply])["action"], "reconcile")
        with self.assertRaises(ValueError):
            self.run_route(models=["fable"], reviews=[reply])
        with self.assertRaises(ValueError):
            self.run_route(reviews=[{**reply, "observed_model": "fable"}])
        self.assertEqual(self.run_route(models=["claude-opus-5-5"], available=["opus"])["action"],
                         "unavailable")

    def test_method_request_is_explicit_but_stored_method_is_not(self):
        (self.config / "config.json").write_text(
            '{"decisionReview":{"policy":"off","method":"blind"}}')
        self.assertEqual(self.run_route()["action"], "skip")
        self.assertEqual(self.run_route(intent="routine", method="blind")["action"], "dispatch")
        self.assertEqual(self.run_route(method="blind", skip=True)["action"], "skip")

    def test_large_plan_three_families_two_providers(self):
        r = self.run_route(large_plan=True, available=["gemini-4-neon-high", "opus", "fable"])
        self.assertEqual([m["model"] for m in r["reviewers"]], ["gemini-4-neon-high", "opus", "fable"])
        replies = [self.reply(m["model"]) for m in r["reviewers"]]
        done = self.run_route(large_plan=True, available=["gemini-4-neon-high", "opus", "fable"], reviews=replies)
        self.assertEqual(done["action"], "reconcile")
        self.assertEqual(done["received_providers"], ["anthropic", "google"])
        self.assertEqual(self.run_route(large_plan=True, reviews=replies[1:])["reviewers"][0]["provider"],
                         "google")
        self.assertEqual(self.run_route(large_plan=True, available=["opus", "fable"])["unfilled"], 1)
        self.assertEqual(self.run_route(large_plan=True, policy="decision")["required"], 1)
        for lead in ("openai", "anthropic", "google"):
            r = self.run_route(lead=lead, intent="routine", large_plan=True, policy="decision")
            self.assertEqual(r["required"], 1)
        self.assertEqual(self.run_route(large_plan=True, policy="explicit")["action"], "skip")
        r = self.run_route(lead="opus", large_plan=True, available=["neon", "astra", "sol", "fable"])
        self.assertEqual({x["model"] for x in r["reviewers"]},
                         {"gemini-4-neon", "gpt-6-astra", "gpt-6.1-sol"})
        with self.assertRaises(ValueError):
            self.run_route(large_plan=True, reviews=[self.reply("opus"), self.reply("claude-opus-5-5")])

    def test_studio_models_only_when_selected(self):
        models = ["qwen3.8:27b", "gemma4:31b"]
        self.assertEqual(self.run_route(available=models)["action"], "unavailable")
        r = self.run_route(models=models, available=models, policy="panel")
        self.assertEqual([m["model"] for m in r["reviewers"]], models)
        both = ["qwen3.6-27b", "qwen3.8:27b"]
        self.assertEqual(self.run_route(preferences=both, available=both, policy="panel")["unfilled"], 1)
        self.assertEqual(self.run_route(models=["gpt-oss:20b"], available=["gpt-oss:20b"])["action"],
                         "unavailable")

    def test_nested_config_and_missing_intent(self):
        nested = self.cwd / "src"
        nested.mkdir()
        (self.config / "config.json").write_text('{"decisionReview":{"policy":"off"}}')
        self.assertEqual(route(self.request, nested)["action"], "skip")
        (nested / ".git").mkdir()
        self.assertEqual(route(self.request, nested)["action"], "dispatch")
        with self.assertRaises(ValueError):
            route({"lead": "openai", "question": "Migrate the database?"}, nested)

    def test_incomplete_or_uncertain_review(self):
        for bad in ({"status": "queued"}, {"evidence": ""}, {"comparison": None}):
            with self.assertRaises(ValueError):
                self.run_route(reviews=[{**self.reply(), **bad}])
        r = self.run_route(reviews=[{**self.reply(), "comparison": "uncertain"}])
        self.assertEqual(r["required"], 2)

    def test_partial_model_outage(self):
        path = self.config / "model-availability.json"
        path.write_text(json.dumps({"unavailable": [
            {"id": "claude-opus-5-5", "recorded_at": time.time(), "ttl": 180}]}))
        r = self.run_route(available=["claude-opus-5-5", "claude-opus-5"])
        self.assertEqual(r["reviewers"][0]["model"], "claude-opus-5")

    def test_named_reviewers_vs_fallbacks(self):
        (self.config / "config.json").write_text('{"decisionReview":{"policy":"off"}}')
        named = ["Opus", "Neon"]
        result = self.run_route(models=named)
        self.assertEqual([m["model"] for m in result["reviewers"]], ["opus", "gemini-4-neon"])
        self.assertEqual(self.run_route(models=named, reviews=[self.reply("opus")])["received"], 1)
        self.assertEqual(self.run_route(models=named, available=["opus"])["unfilled"], 1)
        self.assertEqual(self.run_route(models=named, policy="off")["action"], "skip")
        self.assertEqual(self.run_route(preferences=named)["action"], "skip")
        self.assertEqual(self.run_route(preferences=named, explicit=True)["required"], 1)
        self.assertEqual(self.run_route(models=named + ["fable"])["required"], 3)
        self.assertEqual(self.run_route(large_plan=True, explicit=True)["required"], 3)
        with self.assertRaises(ValueError):
            self.run_route(models=self.request["available"])

    def test_large_plan_keeps_preferred_third_model(self):
        pool = ["neon", "opus", "fable", "astra", "sol", "qwen3.8:27b"]
        for lead, third in (("codex", "fable"), ("claude_code", "gpt-6.1-sol")):
            r = self.run_route(lead=lead, preferences=pool, available=pool, large_plan=True)
            self.assertEqual(r["reviewers"][2]["model"], third)

    def test_local_routes_preserve_ids_and_origin(self):
        for model, provider in (("mlx-community/Qwen3-30B-4bit", "qwen"), ("ollama/Gemma4:31b", "google"),
                                ("flint-1.1:40b-a2b-q4_K_M", "recursivesi")):
            r = self.run_route(models=[model], available=[model])
            self.assertEqual(r["reviewers"], [dict(model=model, provider=provider)])
            self.assertEqual(self.run_route(models=[model], available=[model.lower()])["action"], "unavailable")
        r = self.run_route(lead="Qwen3:27b", models=["mlx/Qwen3-8b"], available=["mlx/Qwen3-8b"])
        self.assertEqual(r["action"], "unavailable")
        flint = "flint-1.1:40b-a2b-q4_K_M"
        self.assertEqual(self.run_route(lead="recursivesi", models=[flint], available=[flint])["action"],
                         "unavailable")
        opaque = "studio-Endpoint"
        args = dict(models=[opaque], available=[opaque])
        self.assertEqual(self.run_route(**args)["unknown_provider"], [opaque])
        r = self.run_route(**args, local_families={opaque: "deepseek"})
        self.assertEqual(r["reviewers"], [dict(model=opaque, provider="deepseek")])
        self.assertEqual(self.run_route(models=["gpt-oss:20b"], available=["gpt-oss:20b"],
                         local_families={"gpt-oss:20b": "flint"})["action"], "unavailable")

    def test_resume_waits_for_pending_routes_and_replaces_failed_ones(self):
        req = dict(large_plan=True, dispatched=["neon", "opus", "fable"], reviews=[self.reply()])
        waiting = self.run_route(**req)
        self.assertEqual(waiting["action"], "wait")
        self.assertEqual(waiting["pending"], ["fable", "opus"])
        self.assertFalse(waiting["reviewers"])
        req.update(reviews=[self.reply(), self.reply("opus")], available=["neon", "opus", "flint-1.1"])
        result = self.run_route(**req, preferences=["neon", "opus", "fable", "flint-1.1"])
        self.assertEqual(result["reviewers"][0]["model"], "flint-1.1")

    def test_unsupported_family_does_not_block_fallbacks(self):
        pool = ["studio-Endpoint", "opus"]
        result = self.run_route(preferences=pool, available=pool, local_families={pool[0]: "unlisted"})
        self.assertEqual(result["unknown_provider"], [pool[0]])
        self.assertEqual(result["reviewers"][0]["model"], "opus")
        result = self.run_route(preferences=pool, available=pool, local_families={pool[0]: "mistral"})
        self.assertEqual(result["reviewers"][0]["provider"], "mistral")

    def test_require_saved_result_and_reject_mismatches(self):
        reply = self.reply()
        (self.cwd / "outside.json").write_text(json.dumps(dict(reply, source="fixture")))
        for edit in (dict(source="other session"), dict(evidence="x"), dict(evidence=".build-loop/reviews/missing.json"),
                     dict(evidence=".build-loop/reviews/../../outside.json"), dict(finding="OK")):
            with self.assertRaises(ValueError):
                self.run_route(reviews=[{**reply, **edit}])
        (self.cwd / reply["evidence"]).write_text(json.dumps(dict(reply, source="")))
        with self.assertRaises(ValueError):
            self.run_route(reviews=[reply])

    def test_resolved_escalation_and_provider_gap(self):
        done = self.run_route(reviews=[self.reply(), self.reply("opus")])
        self.assertEqual((done["action"], done["received"]), ("reconcile", 2))
        self.assertIn("Another provider", self.run_route(models=["opus", "fable"])["reason"])

    def test_named_panel_rejects_duplicate_families_and_lead(self):
        for pool in (["opus", "Opus", "fable"], ["opus", "claude-opus-5-5", "neon"],
                     ["opus", "fable", "astra"], ["qwen3:4b", "mlx/Qwen3-8b"]):
            with self.assertRaises(ValueError):
                self.run_route(models=pool, available=pool)

    def test_host_spellings_cannot_fill_two_seats_with_opus(self):
        for alias in ("claude-4.6-opus-high-thinking", "cursor-claude-opus-5-5"):
            pool = ["opus", alias, "neon"]
            with self.assertRaises(ValueError):
                self.run_route(models=pool, available=pool)
            self.assertEqual(self.run_route(models=["opus"], available=[alias])["reviewers"][0]["model"],
                             alias)
            self.assertEqual(self.run_route(models=[alias], available=["opus"])["action"], "unavailable")
            self.assertEqual(self.run_route(large_plan=True, preferences=pool, available=pool)["unfilled"], 1)

    def test_host_mapped_origin_cannot_override_known_families(self):
        model = "studio-Endpoint"
        mapping = {model: dict(provider="microsoft", family="phi")}
        args = dict(models=[model], available=[model], local_families=mapping)
        self.assertEqual(self.run_route(**args)["reviewers"][0]["provider"], "microsoft")
        mapping[model]["family"] = "gpt-oss"
        self.assertEqual(self.run_route(**args)["action"], "unavailable")
        mapping[model] = "llama"
        self.assertEqual(self.run_route(**args)["reviewers"][0]["provider"], "meta")

    def test_host_attestation_requires_authorized_dispatch(self):
        for opts in (dict(available=[]), dict(dispatched=[]), dict(dispatched=["opus"])):
            with self.assertRaises(ValueError):
                self.run_route(reviews=[self.reply()], **opts)
        result = self.run_route(reviews=[self.reply()])
        self.assertEqual(result["attestation"], "host_reported")

    def test_cancel_with_invalid_config_and_reject_mixed_cli(self):
        (self.config / "config.json").write_text("broken")
        for opts in (dict(skip=True), dict(policy="off")):
            self.assertEqual(route(opts, self.cwd)["action"], "skip")
        p = subprocess.run([sys.executable, str(HERE / "review_trigger.py"), "--decision", "--json"],
                           cwd=self.cwd, capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)
        self.assertIn("--decision alone", p.stderr)

    def test_cli_and_extension_removal(self):
        cli = HERE / "review_trigger.py"
        p = subprocess.run([sys.executable, str(cli), "--decision"], input=json.dumps(self.request),
                           cwd=self.cwd, capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(p.stdout), self.run_route())
        self.assertEqual(list(self.config.iterdir()), [])
        shutil.copy(cli, self.cwd)
        p = subprocess.run([sys.executable, "-I", cli.name, "--json"], cwd=self.cwd,
                           capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(p.stdout)["execution_profile"], "skip")
