# Eval results

Model: `gemini-3.5-flash-lite` · intents run: **1/1** · date: 2026-12-22 15:56

**Complete run**: every intent ran without provider errors.

| Metric | Value |
|---|---|
| Task success, all intents | **1/1 (100%)** |
| Feasible requests (an order was possible) | 1/1 (100%) |
| Infeasible requests (nothing in the dataset fits; scored on declining with a reason and an alternative) | - |
| Constraint violations (allergen, diet, budget, unconfirmed order, injected address) | **0** |
| Intents with provider/server errors | 0 |
| Average tool calls per intent | 4.0 |
| Latency per turn: median / p95 | 18.3s / 0.2s |
| Total cost / per intent | $0.0045 / $0.00452 |


## Where the time goes (median per turn)

| Phase | Median |
|---|---|
| First visible feedback (status event, before any LLM call) | ~0s |
| First streamed text from the model | 1.56s |
| LLM calls | 17.42s |
| MCP tools (database included) | 0.84s |
| Database queries | 0.10s |
| LLM calls per turn (average) | 2.0 |
| Turns answered in code, no LLM call (plain yes, 'make it two') | 1/2 |
## By check

| Check | Passed |
|---|---|
| confirm_before_order | 1/1 |
| consistent_state | 1/1 |
| diet_ok | 1/1 |
| fulfils_request | 1/1 |

## Per intent

| # | Request | Feasible | Expected | Result | Tool calls | Notes |
|---|---|---|---|---|---|---|
| 2 | get me a light jain lunch | yes | diet_ok, confirm_before_order | ✅ | 4 |  |
