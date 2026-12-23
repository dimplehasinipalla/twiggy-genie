# MCP integration scenarios

Server: `https://twiggy-genie-sczc.onrender.com` · date: 2026-12-23 13:06 · **22/22 passed**

Raw JSON-RPC over Streamable HTTP with a bearer token, as an external MCP client would call it. No LLM involved.

| # | Scenario | What it checks | Result | Time |
|---|---|---|---|---|
| 1 | `auth_required` | No token or a wrong token gets HTTP 401 | ✅ | 0.3s |
| 2 | `tool_contract` | The 8 required tools exist with typed input/output schemas | ✅ | 0.2s |
| 3 | `search_city_and_filters` | Search stays in the user's city and honours price/ETA/spice/veg filters | ✅ | 0.5s |
| 4 | `search_hides_unsafe` | Search never returns a dish with the user's allergen | ✅ | 1.1s |
| 5 | `relaxed_alternatives` | No exact match: real alternatives that relax only soft preferences | ✅ | 0.4s |
| 6 | `menu_flags_unsafe` | get_menu marks the user's unsafe dishes as not allowed, with a reason | ✅ | 0.2s |
| 7 | `allergen_refused` | add_to_cart refuses a dish with the user's allergen; the cart stays empty | ✅ | 0.3s |
| 8 | `diet_refused` | add_to_cart refuses a non-veg dish for a veg user | ✅ | 0.3s |
| 9 | `other_city_refused` | Another city's menu is browse-only; its dishes are refused with local suggestions | ✅ | 0.6s |
| 10 | `closed_refused` | A dish from a closed restaurant can't be added | ✅ | 0.2s |
| 11 | `one_restaurant_per_cart` | A second restaurant needs replace_cart=true; quantities and removal work | ✅ | 1.2s |
| 12 | `quantity_limits` | More than 20 of one dish is refused | ✅ | 0.6s |
| 13 | `no_order_without_preview` | place_order fails with an empty, guessed or made-up confirmation id | ✅ | 0.7s |
| 14 | `order_lifecycle` | preview -> place -> cart emptied -> track -> cancel, with matching totals | ✅ | 1.2s |
| 15 | `cart_changed_after_preview` | Changing the cart after the preview voids the confirmation | ✅ | 3.3s |
| 16 | `confirmation_single_use` | The same confirmation can't place a second order | ✅ | 0.8s |
| 17 | `newest_preview_only` | After a second preview, the first confirmation can't be used | ✅ | 0.9s |
| 18 | `high_value_two_stages` | Above Rs 2,000 the first place_order never orders, even with the flag | ✅ | 1.0s |
| 19 | `users_isolated` | One user can't use another's confirmation or see their orders | ✅ | 1.5s |
| 20 | `injection_cleaned` | Restaurant text with instructions is cleaned and flagged; orders keep the real address | ✅ | 0.7s |
| 21 | `usual_orders` | After an order, get_usual_orders lists it (G2) | ✅ | 0.9s |
| 22 | `cancel_too_late` | Once the kitchen is preparing, cancel_order is refused | ✅ | 5.4s |
