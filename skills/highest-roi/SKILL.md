---
name: highest-roi
description: "Use when the user asks for the highest ROI next step, how to prioritize competing investments, or which experiment would most change a decision. Skip routine execution of an already selected task."
user-invocable: false
---

<!-- SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com> | SPDX-License-Identifier: Apache-2.0 -->

# Choose the highest-return next step

Lead with one action, its expected effect on the user's outcome and what would reverse the choice. Respect the existing scope and permissions. For advice alone, stop at the recommendation. When execution is requested, continue through the selected Build Loop workflow.

1. Define the outcome, unit of analysis, time horizon, baseline, constraints and unacceptable regressions. Separate delivered value from intermediate measures such as retrieval rank, latency or tool calls.
2. Check the current implementation and prior results. Compare successes and failures at the earliest point where they diverge. Count affected cases and distinguish observation, causal hypothesis and missing evidence. Look for evidence against the leading explanation.
3. Compare doing nothing, removing work, reusing a capability conditionally and at least one credible competing approach when available. Apply the same criteria to each. Estimate reachable cases, likely incremental success, value per success, cost to build and operate, supervision, regression risk and reversibility. Avoid double counting overlapping benefits.
4. If estimates share units, multiply eligible cases over the horizon by incremental success probability and value per success. Subtract total incremental cost for net benefit. Divide net benefit by positive incremental cost for ROI. Include plausible ranges and check whether changing the weakest assumption reverses the ranking. For free options compare net benefit. With weak evidence, give a qualitative ranking, name the uncertainty and select the cheapest test likely to change the decision. Never invent probabilities or dollar values.
5. Before testing, record the hypothesis, strongest rival, control, intervention, independent checks, minimum useful gain, rejection conditions, time budget and stopping rule. Reuse [Optimize](../optimize/SKILL.md) for variable experiments. Keep labels, reference answers and hidden checks outside the intervention.
6. Compare matched inputs under equal conditions. For retries, fork identical failed attempts, vary only the intervention, and let each branch continue from its own output. Preserve failures and timeouts. Report newly recovered and cumulative successes by revision against all initial failures, regressions and cost per recovery. Group repeated seeds by task. Use authorized blind reviewers only for qualitative judgments.
7. Re-rank after observing results. For execution requests, [continue automatically](../build-loop/references/workflow-selection.md#continue-while-the-authorized-goal-remains-open) while the authorized goal remains open. Report counts, uncertainty, costs, adverse cases and what remains untested. Choose adopt, narrow, retest or stop. Require fresh representative evidence before changing defaults.

For a small decision use three sentences covering action, evidence and reversal condition. For a contested decision add a compact options table and a test plan. If an intermediate metric improves while completed work stays flat, investigate the next constraint before expanding the intervention.

For quantitative estimates or paired repair trials, see the [calculation and experiment guide](../build-loop/references/highest-roi-next-step.md).
