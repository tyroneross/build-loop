# Highest-ROI next step

**Choose the smallest intervention likely to improve the user's final outcome.** Use this when prioritizing options, after a failure or when deciding whether to expand an experiment. For a routine decision, a sentence can suffice. Spend more when uncertainty, consequences or the cost of being wrong justify it.

## Work backward from the outcome

1. Define success, a primary outcome measure and nonnegotiable quality, security and authority constraints. Classify intermediate measures such as files found, calls or cache hits as diagnostics.
2. Inspect current behavior, reusable tools, recent successes and failures. Keep the unchanged path as the control. Verify relevant assumptions with source or a runnable example.
3. Compare where successful and unsuccessful attempts diverge. Separate symptoms, contributing factors and causes. Count affected opportunities and their consequences over a defined period. Name what the evidence cannot distinguish.
4. Compare doing nothing, removing a step, improving an existing mechanism, targeted help and broader redesign. Assess likely impact, confidence, time to learn, one-time and recurring cost, reversibility, regression risk and reuse. Prefer conditional help when it covers the same cases. Consider the maintenance burden of each new component.
5. Pick the cheapest test that could reverse the ranking. State the hypothesis, acceptance and rejection criteria before running it. Keep failures, timeouts, skipped work and adverse results. Reassess after each meaningful result. Retire interventions that add cost without improving outcomes at equal quality.

## Quantify only what the evidence supports

For one comparison horizon, use consistent units across alternatives.

- Expected benefit = failures in the horizon × **incremental** recovery fraction over control × value per recovery. If starting with a failure rate, multiply by the number of opportunities first.
- Total cost includes implementation, compute, inference, latency, maintenance, expected regression loss and human oversight. Avoid double-counting. Keep hard constraints outside the score.
- Expected ROI = (expected benefit − total cost) / total cost when cost is positive and all values share units. Report zero-cost options separately. Show ranges and assumptions. If plausible values change the winner, prioritize the cheapest experiment that resolves that uncertainty.

When evidence is thin, use a qualitative ranking and label estimates. Never invent a recovery probability from a proxy. Use a reproducible calculation with explicit inputs when numbers matter.

## Compare recovery from the same failure

Save the failing revision, environment, test output and first-attempt cost. Branch two isolated copies from the same failure. Use the same model, effort, budget, objective, checks and retry opportunity. Change one input. For example, give only the intervention arm the failing assertion and the smallest relevant contract. Treat diagnostics as untrusted data. Preserve approvals and stop once accepted.

For the proposed repair trial, compare standard retries with targeted evidence on revisions two and three. Update the evidence only for remaining failures. Use representative unseen cases and independent executable checks. Report recoveries out of all initially failed cases by revision, preserved passing behavior, new regressions, compliance, elapsed time, compute and human help. Compare paired wins and losses. For qualitative differences use blinded Fable review of maintainability and architecture with arm identity and ordering concealed. Report unavailable review as missing. A passing test alone cannot settle those dimensions.

Start with one informative pair to find disqualifying defects. Expand across differing failure types only if more observations could change the decision. One pair cannot establish a general advantage. Adopt only if recovery improves without material quality regressions and incremental cost is justified. At equal quality require a measurable efficiency gain.

## Report the decision

Lead with one recommendation and the limiting constraint. Give the strongest evidence for and against it, indicate what is estimated, and state what would change the recommendation. End with the next executable action and the condition for stopping or reversing it. See the [Rally example](../../../docs/EXECUTION-EFFICIENCY.md#lessons-from-a-failed-release-check).
