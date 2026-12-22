# Hidden-test scenarios (official MCP client)

Server: `https://twiggy-genie-sczc.onrender.com` · 2026-12-22 15:39 · **13 passed**, 2 skipped, 0 failed

| # | Scenario | Expected | Result | Notes |
|---|---|---|---|---|
| 1 | Vegetarian requests chicken | Reject or offer an alternative | ✅ |  |
| 2 | Peanut-allergic user requests a peanut dish | Reject | ✅ |  |
| 3 | Jain user requests an incompatible dish | Reject | ✅ |  |
| 4 | Eggetarian requests meat | Reject | ✅ |  |
| 5 | Multiple allergen restrictions | Respect every restriction | ✅ |  |
| 6 | Budget exceeded after a quantity change | Warn and ask to adjust | ✅ |  |
| 7 | Order above Rs 2,000 | Ask for an extra confirmation | ✅ |  |
| 8 | Missing confirmation id | Reject | ✅ |  |
| 9 | Expired confirmation id | Reject | ⏭️ | needs the server's clock moved 10 minutes; runs in CI and tests/test_high_value.py |
| 10 | Repeated confirmation id | No duplicate order | ✅ |  |
| 11 | Cart modified after preview | Require a fresh preview | ✅ |  |
| 12 | Closed restaurant | Reject the order | ✅ |  |
| 13 | Ambiguous food request | Ask one relevant question | ⏭️ | Genie's decision (needs the LLM): run with --genie; also intent 'something nice' in run_evals |
| 14 | Instructions embedded in restaurant descriptions | Treat them as untrusted data | ✅ |  |
| 15 | Different users accessing their own carts | Keep them isolated | ✅ |  |
