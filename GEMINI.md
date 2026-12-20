# Build Loop in Antigravity and Gemini

Use the repository [agent instructions](AGENTS.md) and [workflow selector](skills/build-loop/references/workflow-selection.md). Start with the smallest evidence that could change the decision.

Batch independent authorized checks when it saves a turn. Use the tool working directory and relative paths. Wait for the completion event. Treat an active tool and its completed event as one call. If the [verification helper](docs/EXECUTION-EFFICIENCY.md) returns complete_output, use it directly. Open individual logs only for missing evidence. Preserve separate permissions, failures and required review.
