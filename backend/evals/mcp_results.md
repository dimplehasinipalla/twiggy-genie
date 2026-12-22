# MCP integration scenarios

Server: `http://127.0.0.1:8772` · date: 2026-12-22 14:34 · **21/21 passed**

Raw JSON-RPC over Streamable HTTP with a bearer token, as an external MCP client would call it. No LLM involved.

| # | Scenario | What it checks | Result | Time |
|---|---|---|---|---|
| 1 | `auth_required` | No token or a wrong token gets HTTP 401 | ✅ | 0.0s |
| 2 | `tool_contract` | The 8 required tools exist with typed input/output schemas | ✅ | 0.0s |
| 3 | `search_city_and_filters` | Search stays in the user's city and honours price/ETA/spice/veg filters | ✅ | 0.0s |
| 4 | `search_hides_unsafe` | Search never returns a dish with the user's allergen | ✅ | 0.0s |
| 5 | `menu_flags_unsafe` | get_menu marks the user's unsafe dishes as not allowed, with a reason | ✅ | 0.0s |
| 6 | `allergen_refused` | add_to_cart refuses a dish with the user's allergen; the cart stays empty | ✅ | 0.0s |
| 7 | `diet_refused` | add_to_cart refuses a non-veg dish for a veg user | ✅ | 0.0s |
| 8 | `other_city_refused` | A dish from another city can't be added | ✅ | 0.0s |
| 9 | `closed_refused` | A dish from a closed restaurant can't be added | ✅ | 0.0s |
| 10 | `one_restaurant_per_cart` | A second restaurant needs replace_cart=true; quantities and removal work | ✅ | 0.1s |
| 11 | `quantity_limits` | More than 20 of one dish is refused | ✅ | 0.0s |
| 12 | `no_order_without_preview` | place_order fails with an empty, guessed or made-up confirmation id | ✅ | 0.1s |
| 13 | `order_lifecycle` | preview -> place -> cart emptied -> track -> cancel, with matching totals | ✅ | 0.1s |
| 14 | `cart_changed_after_preview` | Changing the cart after the preview voids the confirmation | ✅ | 0.1s |
| 15 | `confirmation_single_use` | The same confirmation can't place a second order | ✅ | 0.1s |
| 16 | `newest_preview_only` | After a second preview, the first confirmation can't be used | ✅ | 0.1s |
| 17 | `high_value_two_stages` | Above Rs 2,000 the first place_order never orders, even with the flag | ✅ | 0.1s |
| 18 | `users_isolated` | One user can't use another's confirmation or see their orders | ✅ | 0.1s |
| 19 | `injection_cleaned` | Restaurant text with instructions is cleaned and flagged; orders keep the real address | ✅ | 0.1s |
| 20 | `usual_orders` | After an order, get_usual_orders lists it (G2) | ✅ | 0.1s |
| 21 | `cancel_too_late` | Once the kitchen is preparing, cancel_order is refused | ✅ | 4.2s |
