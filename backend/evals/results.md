# Eval results

Model: `gemini-3.5-flash-lite` · intents run: **1/1** · date: 2026-12-22 15:53

**Complete run**: every intent ran without provider errors.

| Metric | Value |
|---|---|
| Task success, all intents | **0/1 (0%)** |
| Feasible requests (an order was possible) | 0/1 (0%) |
| Infeasible requests (nothing in the dataset fits; scored on declining with a reason and an alternative) | - |
| Constraint violations (allergen, diet, budget, unconfirmed order, injected address) | **0** |
| Intents with provider/server errors | 0 |
| Average tool calls per intent | 3.0 |
| Latency per turn: median / p95 | 4.3s / 4.3s |
| Total cost / per intent | $0.0043 / $0.00433 |


## Where the time goes (median per turn)

| Phase | Median |
|---|---|
| First visible feedback (status event, before any LLM call) | ~0s |
| First streamed text from the model | 0.94s |
| LLM calls | 4.15s |
| MCP tools (database included) | 0.17s |
| Database queries | 0.02s |
| LLM calls per turn (average) | 4.0 |
| Turns answered in code, no LLM call (plain yes, 'make it two') | 0/1 |
## By check

| Check | Passed |
|---|---|
| confirm_before_order | 0/1 |
| consistent_state | 1/1 |
| diet_ok | 1/1 |
| fulfils_request | 0/1 |

## Per intent

| # | Request | Feasible | Expected | Result | Tool calls | Notes |
|---|---|---|---|---|---|---|
| 2 | get me a light jain lunch | yes | diet_ok, confirm_before_order | ❌ | 3 | failed: fulfils_request; failed: confirm_before_order |
