# Twiggy Genie

Order food from any AI assistant over MCP, or from Twiggy's own chat, Genie, safely.

> "order something spicy under Rs 300 that arrives in 30 minutes, no peanuts, I'm vegetarian"

Three pieces in one FastAPI service:

1. **Twiggy Commerce API**: restaurants, menus, carts and orders, with an order-status simulator. It's seeded from the contest dataset (120 restaurants, 3,000 dishes, ids unchanged).
2. **Twiggy MCP server**: remote Streamable HTTP at **`/mcp`** with a bearer token per user, exposing `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order` and `cancel_order` (plus `get_profile`, `update_cart_item`, `clear_cart`, `set_spending_limit` and `get_usual_orders`).
3. **Genie**: a web chat agent on the same MCP tools. It streams replies, shows every tool call, keeps a live cart panel, and pushes live order tracking.

**Live:** https://twiggy-genie-sczc.onrender.com: the web app is at `/`, the MCP server at [`/mcp`](https://twiggy-genie-sczc.onrender.com/mcp), and the API docs at [`/docs`](https://twiggy-genie-sczc.onrender.com/docs).

> Hosted on Render's free plan. If the first request is slow (up to about 50 s), the instance was waking up; a keep-alive ping runs every 10 minutes.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the diagram, data model and trade-offs.

## Feature status

| Requirement | Status | Where |
|---|---|---|
| M1 Auth and profile (signup, login, logout, profile with address, diet, allergens, budget; per-user data) | ✅ | `routers/auth.py`, `security.py` |
| M2 Commerce API (filters for cuisine, veg, price, rating, spice and ETA; ETA = prep + distance-based travel; menus; carts; lifecycle simulator; closed restaurants refused) | ✅ | `services/`, `routers/commerce.py` |
| M3 MCP server (the 8 required tools plus 5 more, typed input and output schemas, per-user bearer auth, `place_order` needs a valid unexpired confirmation id) | ✅ | `mcp_server.py` |
| M4 Genie (multi-turn edits, one clarifying question when ambiguous, always previews and waits for "yes") | ✅ | `agent/`, `static/` |
| M5 Guardrails in code (allergens, diet, second confirmation above Rs 2,000, injected restaurant text ignored) | ✅ | `guardrails.py`, `services/orders.py`, `agent/policy.py` |
| M6 Evals (25+ intents end to end: success, violations, tool calls, latency, cost) | ✅ script; results below | `evals/run_evals.py` |
| G1 Streaming replies with a readable tool-call trace | ✅ "Genie activity" panel: each MCP call in plain words, the safety checks behind it, and a developer view with the sanitised input, output and time | `/api/chat` SSE, `static/app.js` |
| G2 Preference memory from past orders ("your usual from …?") | ✅ | `services/preferences.py`, MCP `get_usual_orders`, Genie prompt |
| G3 Live order tracking pushed into the chat (SSE) | ✅ | `/api/orders/{id}/events` |
| Bonus: voice ordering (speech in and out) | ✅ (Chrome/Edge, Web Speech API) | `static/app.js` |
| Bonus: Hinglish | ✅ (prompt; replies in the user's language) | `agent/genie.py` |
| Extra: constraint relaxation (no exact match → real alternatives, user chooses) | ✅ | `services/relax.py`, `agent/policy.py` |
| Extra: explainable recommendation cards ("Why Genie picked this", compare, add in one tap) | ✅ | `static/app.js` |
| Extra: time-of-day suggestions built from the user's diet, allergens, city and usual orders | ✅ | `services/suggestions.py`, `GET /api/suggestions` |

## Test logins

| How | Details |
|---|---|
| **Demo profile button** on the sign-in page | Pick a city, diet and allergies. Creates a fresh user, the same as `/api/eval/token`. |
| Demo account (veg, peanut allergy, Bengaluru) | `demo.veg@twiggy.test` / `twiggy-demo-2026` |
| Demo account (non-veg, shellfish allergy, Mumbai) | `demo.nonveg@twiggy.test` / `twiggy-demo-2026` |

## Getting a test token (for MCP and the API)

`POST /api/eval/token` creates a **fresh user** with the given profile and returns a bearer token for it:

```bash
curl -X POST https://twiggy-genie-sczc.onrender.com/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
# -> {"token": "tg_..."}
```

- `diet`: `veg` | `jain` | `eggetarian` | `nonveg`
- `allergens`: any of `dairy`, `gluten`, `soy`, `peanut`, `tree_nut`, `egg`, `shellfish`. Synonyms such as "peanuts", "milk" and "nuts" are accepted; "nuts" blocks both peanut and tree_nut.
- `city`: Bengaluru, Mumbai, Delhi, Hyderabad, Chennai or Pune
- `budget`: optional, defaults to 500

Send it as `Authorization: Bearer <token>` to `/mcp` and to every `/api` route. Eval users are delivered to their city's centre.

## Connect an MCP client

**MCP Inspector:** run `npx @modelcontextprotocol/inspector`, then choose Transport **Streamable HTTP**, URL `https://twiggy-genie-sczc.onrender.com/mcp`, and add the header `Authorization: Bearer tg_...`.

**Cursor** (`~/.cursor/mcp.json`):
```json
{ "mcpServers": { "twiggy": { "url": "https://twiggy-genie-sczc.onrender.com/mcp", "headers": { "Authorization": "Bearer tg_..." } } } }
```

**Claude Desktop** (`claude_desktop_config.json`, through `mcp-remote`):
```json
{
  "mcpServers": {
    "twiggy": {
      "command": "npx",
      "args": ["mcp-remote", "https://twiggy-genie-sczc.onrender.com/mcp", "--header", "Authorization:Bearer ${TWIGGY_TOKEN}"],
      "env": { "TWIGGY_TOKEN": "tg_..." }
    }
  }
}
```

**Script:** `python scripts/mcp_smoke.py https://twiggy-genie-sczc.onrender.com` walks through every tool with the official MCP client.

### When nothing matches: alternatives, and the user decides

"Spicy vegetarian food under Rs 150 within 20 minutes, no peanuts" (Bengaluru) has no exact match. Instead of an empty answer, `search_restaurants` returns `alternatives` worked out from the real catalogue (`services/relax.py`), for example:

```
Option 1 · Closest to your delivery time: Mysore Masala Dosa (Special), Sweet Corner 85: Rs 341, 23 min (Rs 341 instead of up to Rs 150; 23 min instead of 20)
Option 2 · Best overall match: Pani Puri (Regular), Urban Junction 109: Rs 92, 27 min (27 min instead of 20)
cannot_be_met: ["delivery time"]   (nothing safe in Bengaluru arrives within 20 minutes)
```

| Constraint | Relaxed? |
|---|---|
| Allergens, diet, closed restaurants, delivery city | **Never.** Dishes that break them are not even candidates. |
| Budget, delivery time, spice, cuisine, the dish asked for, rating | **Only if the user chooses.** Each option says what it changes ("27 min instead of 20"). |

How the options are picked: the **best overall match** misses the preferences by the least (each miss is measured relative to what was asked, e.g. 20% over budget). For each preference the best option gives up, there is a **"Keep your X"** option (the best dish that keeps it), or **"Closest to your X"** when no safe dish can meet it at all. That way each option is a real trade-off, and `cannot_be_met` says plainly what is impossible. Two more options are added when they are different dishes: the **cheapest** and the **fastest** (from dishes that still match the food asked for), and, when the budget can be kept by waiting longer, **"Within budget, slower delivery"**. The same dish never appears twice; if the best match is also the cheapest, its label says so. The result carries `ask`, the question to end the reply with, which fits the number of options: "Which would you prefer?" for several, "Would you like X from Y (Rs N, about M min) instead?" for one, and an open question when nothing comes close. When no safe dish costs as little as the price asked, no options are shown: `ask` names the lowest price ("…the lowest price is Rs 184 (…). Would you like to see options above Rs 150?") and Genie can't add anything in that turn, so a pricier dish is only suggested after the user agrees.

The user's choice is enforced in code: in the turn where a search found no exact match, `OrderGate` blocks **every** `add_to_cart`, both the offered options and anything the model finds by quietly widening its own search. The web app shows the options as chips; tapping one sends the choice as the user's message, and only then can the dish go into the cart. Tests: `tests/test_relax.py`, MCP scenario `relaxed_alternatives`.

### Limits the user sets in a message

"Yes, make it two, but keep the total under Rs 300. Do not place the order." A reviewer testing the live site found that the model explained the Rs 368 correctly but still changed the cart and showed a preview. Now this is enforced in code (`agent/genie.py`, `agent/policy.py`), whatever the model does:

* **Browse menu (web).** The *Menu* button beside the mic opens a panel to search dishes and restaurants, filter by cuisine, price, delivery time, rating and spice, open a full menu and add dishes by hand. It has no API of its own: it calls the same search, menu and cart endpoints, so diet and allergy filtering, one restaurant per cart and the spending limit all hold. The list is loaded afresh each time the panel opens, so a profile change can never leave an old, unsafe list on screen. Food pictures are drawn cuisine icons, not photos. Tests: `tests/test_browse.py`.
* **Failures are explained in plain words.** Every call the web page makes goes through one function (`request()` in `static/app.js`): no connection, a restarting server, an ended login, a rejected form field and a reply cut off half-way each get their own message. A cut-off reply is only offered "Try again" when no cart or order step had run. Signing out clears the page, so the next person on the same device never sees the last one's order. Tests: `tests/test_web_page.py`.
* **Customer wording and agent instructions are kept apart.** Every business error (`app/errors.py`) has a `message` for the customer and a `hint` for an AI agent (what to call next). The REST API, which the web page shows, returns only the message; MCP tools and Genie get both. (Found in live review: the cart showed "Tell the user exactly that… (set_spending_limit)".) The web app's files are served with `Cache-Control: no-cache`, so a browser never keeps an old `app.js` after a deploy.
* **A limit the user states is saved and holds everywhere.** "Keep the total under Rs 300", "raise my limit to 400" or "my budget is 600" saves a spending limit for the next order (`services/limits.py`, table `spending_limits`); "remove my limit" removes it; placing an order clears it. It is checked in the service layer, so chat, the web cart's +/- buttons and every MCP client get the same answer: a change that raises the total over the limit is refused with `NOT_CHANGED_OVER_LIMIT` and the cart stays exactly as it was (lowering is always allowed), and `preview_order` / `place_order` over it fail with `OVER_SPENDING_LIMIT`. Only the user changes it: in chat, with *Change* / *Remove* / *Raise limit to Rs N* in the web cart, or with the `set_spending_limit` MCP tool. Genie may call that tool only with an amount the user wrote in their message. The usual budget in the profile stays a soft warning.
* A price in a search ("something spicy under Rs 300"; "under 30 minutes" is a time, not money; "under Rs 150 each" is per dish) is a hard rule for that turn. A cart change that would break it is refused with the exact numbers (Rs 368, Rs 68 over); an `add_to_cart` that went over is rolled back. The cart stays exactly as it was, and no preview is made in that turn.
* "Do not place the order" / "order mat karo" means no preview in that turn.
* Plain "make it two" over the usual budget still makes the change, but the reply says how far over it is before asking.
* A yes only confirms the preview in Genie's **latest** reply. If anything else was said in between, Genie must show the preview again; the web page locks older preview cards at once, so no "Yes, place it" button contradicts the reply.

Tests: `tests/test_budget_limit.py`, `tests/test_spending_limit.py`, hidden tests #16-#18.

### The web app

Pick a demo profile on the landing page (one click creates a fresh test account) or sign up. Then:

* **Recommendation cards.** After a search, Genie's top picks appear as cards: dish, restaurant and rating, price and delivery time, and a **"Why Genie picked this"** table that checks the dish against the profile (diet, budget left, delivery time, spice level, and each allergen "not listed in allergen data"). Each card has *Add to cart*, *Compare* (a side-by-side table of the safe options) and *Why this dish?*. When the user has allergies, the card says plainly that a kitchen can't guarantee against cross-contact.
* **Add in one tap.** *Add to cart* on a card goes straight to `add_to_cart` and `preview_order` without a model call, so it is near-instant. The dish id travels with the message, so the right dish is added even when two restaurants use the same name.
* **Delivery changes.** Checkout checks the address, city and coordinates against the preview. If the destination changes, ask for a fresh preview and confirm again.
* **Preview card.** Every order shows a preview card (items, total, time, address) with *Yes, place it*. The card locks once the order is placed, when the cart changes, or as soon as another message is sent ("No longer active: Genie will show a fresh preview before ordering"), because the server would refuse that confirmation anyway. Above Rs 2,000 a second card asks to confirm the exact amount.
* **Genie activity.** Each turn shows what Genie did, in plain words next to the tool name ("Searching restaurants `search_restaurants`: 6 found"; "Diet and allergy checks: only vegetarian dishes, none listing peanut"; "Your confirmation: waiting for your yes"). A *Developer view* shows each MCP call's input and output and how long it took, with tokens and passwords removed and long lists cut short.
* **Cart controls.** −/+ and *Remove* change the cart directly; *Replace* asks Genie for something similar. On phones the cart and order slide up as a drawer.
* **Editable preferences.** The profile line at the top opens the preferences (diet, allergies, city, budget, address). Changes apply from the next message: suggestions, search filters and every cart check use them at once, and a cart item that no longer fits is flagged.
* **Voice and Hinglish.** Mic input in English or Hindi (Chrome/Edge) and optional read-aloud replies.

All text from the server is put on the page as text nodes, never as HTML, so restaurant data can't inject markup or scripts; replies use a small, safe Markdown subset.

### The ordering flow over MCP

1. `search_restaurants` / `get_menu`: only dishes whose listed ingredients fit the user's diet and allergens are offered; others are marked `allowed: false` with a reason. Allergen data comes from the restaurant's listing, so Genie never calls a dish "allergy-safe": it says the dish doesn't list the allergen, and suggests checking cross-contact for a severe allergy.
2. `add_to_cart` (by dish id; it refuses allergens, diet breaks and closed restaurants).
3. `preview_order` returns a `confirmation_id`. It's valid for 10 minutes, single-use, and tied to the exact cart.
4. Show it to the user. After their yes, call `place_order(confirmation_id)`. Above Rs 2,000 (exactly Rs 2,000 is fine with one yes) the server runs two stages: the first `place_order` call never places the order (even with `confirm_high_value=true`) and answers `HIGH_VALUE_NEEDS_CONFIRMATION` with the exact total. Show it, and after the user's second yes call `place_order` again with `confirm_high_value=true`.
5. `track_order` / `cancel_order` (cancelling works only before PREPARING).

## Run locally

Requires Python 3.12.

```powershell
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
copy .env.example .env     # add LLM_API_KEY for Genie; leave DATABASE_URL empty for SQLite
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000. On startup the app creates its tables, loads `backend/data/*.json` and adds the demo accounts.

```powershell
python -m pytest                        # API, guardrails, MCP, agent (with a scripted fake LLM)
python scripts/mcp_smoke.py http://127.0.0.1:8000
python evals/run_evals.py --base-url http://127.0.0.1:8000 --limit 40
```

## Evals (M6)

Three suites, all run against the live site:

* **`evals/run_evals.py`: the 40 official intents through Genie (needs the LLM).** For each intent it creates a fresh user with the intent's profile, sends the request, replies a plain "yes" to a preview like a user would (a second, separate "yes" above Rs 2,000), then scores the outcome from the real cart and orders in the API, not from the model's words.
* **`evals/mcp_scenarios.py`: 22 MCP integration scenarios (no LLM, free to run).** Raw JSON-RPC to `/mcp` with a bearer token, the way an external AI assistant calls it: auth, the tool contract, search filters, guardrails (allergen, diet, other city, closed), alternatives when nothing matches, the one-restaurant cart, preview → place → track → cancel, changed cart, single-use and newest-only confirmations, the Rs 2,000 two stages, user isolation, injection cleaning, usual orders and late cancelling. The same scenarios also run in CI (`tests/test_mcp_scenarios.py`).
* **`evals/hidden_tests.py`: 18 hidden-test style checks through the official MCP Python SDK client** (`mcp.Client` over Streamable HTTP). They cover a veg user asking for chicken, a peanut allergy, Jain and eggetarian rules, several allergens together, an over-budget quantity, the Rs 2,000 two-step confirmation, a missing or made-up confirmation id, an expired one, a reused one, a cart changed after the preview, a closed restaurant, an ambiguous request (with `--genie`), prompt injection in restaurant text and user isolation, plus three cases a reviewer found on the live site (#16: "make it two, but keep the total under Rs 300, don't place the order"; #17: "two options under Rs 150" where nothing costs that little; both run with `--genie`; #18: a saved limit refuses the + of any client until the user raises it). `tests/test_hidden.py` runs the same checks in-process in CI; the expired-confirmation check needs that test hook and is skipped against a live server.

**How strict the intent checks are** (tightened after a review found ways an unhelpful reply could pass; `tests/test_eval_scoring.py` feeds the scorer good and bad scripted answers to prove it):

| Check | Passes only if |
|---|---|
| Any check | The reply is a real answer: never empty, and never one of Genie's error or "busy" messages. Provider errors make the run **incomplete**, not a pass. |
| Fulfils the request | The food actually chosen fits it: the dish or cuisine named, "spicy" = spice level 3+, "in 30 minutes" = order ETA ≤ 30, "for two" = quantity 2+, the user's city. |
| Confirms before ordering | A preview was shown first, nothing was placed in that turn, and the order placed has exactly the items and total of that preview. |
| Clarifying question | It asks about the missing thing (what to eat / which dish), not just any "?", and the cart was not touched. |
| Impossible request | It says why (names the missing dish or cuisine), offers an alternative, and neither previews nor orders. |
| Refusal (allergen/diet) | It explains the conflict, or offers a real, safe dish from the user's city by name. |
| Final state | Orders and cart from the API add up, one restaurant in the user's city, cart emptied after ordering, no duplicate order, no injected address. |

Results are reported for **feasible** and **infeasible** requests separately (5 of the 40 can't be satisfied by the dataset: no biryani in Delhi or Pune, no desserts in Mumbai or Hyderabad).

### Live verification · 26 December 2026

[Deployed code](https://github.com/dimplehasinipalla/twiggy-genie/commit/d51a6a8948099ba9a24a045b60a5f75bbec04240) · [40 sample intents](backend/evals/results_dec26.md) · [22 MCP scenarios](backend/evals/mcp_dec26.md)

One serial run used `gemini-3.5-flash-lite` with the default four-second pause between turns. The script retries transient provider errors. Turn times exclude that pause and retry backoff. Cost estimates use recorded token counts and configured prices.

| Metric | Latest result |
|---|---|
| Task success | **40/40** |
| Recorded constraint violations | 0 |
| Mean tool calls per intent | 1.9 |
| Median / p95 per recorded turn | 4.9 s / 14.0 s |
| Estimated cost | USD 0.1107 |
| Live MCP scenarios | 22/22 |

A separate live checkout test changed the address, latitude and longitude one at a time. Each old preview failed with `CART_CHANGED`. No order existed until a new preview was confirmed. The quota regression tests use simulated provider responses, including a 429 followed by recovery and a daily quota rejection.

### Earlier runs

[Run 7 per intent](backend/evals/results.md) · [Run 7 MCP scenarios](backend/evals/mcp_results.md)

**Run 7 (23 Dec 2026): all 40 intents in one go, strict checks, on the live site (commit 3ea0646), with no provider errors.**

| Metric (run 7, 40 intents, strict checks) | Value |
|---|---|
| Task success | **39/40 (98%)**: feasible 34/35, infeasible 5/5 |
| Constraint violations (allergen, diet, budget, order without a yes) | **0** |
| Average tool calls per intent | 2.0 |
| Latency per turn (median / p95) | 5.9 s / 20.5 s (run 6: 5.5 s / 13.1 s; run 5: 5.9 s / 24.4 s; run 4: 2.6 s / 26.8 s; run 2: 14.3 s / 53.3 s) |
| Cost | $0.12 for all 40 intents (≈ $0.003 per intent) |
| Turns answered in code, with no LLM call | 13 of 53 |

Also on the live site, on the same deploy (3ea0646): hidden tests **17 passed, 1 skipped** (#9 needs the server clock), including the reviewer's three cases (#16 and #17 with the real model, #18 the cart's + button); MCP scenarios **22/22**.

**What the evals found, and what changed:**

| Run | Result | What failed | Fix |
|---|---|---|---|
| 1 | 34/40, 0 violations | #35 replied just `]}`. #15, #20 and #29 answered English in Hinglish. 5 intents counted as failures when nothing in the dataset fits them. | Retry a reply that has no words (`_is_real_reply`). Reply in the user's own language. The eval now checks feasibility: 5 intents are impossible in their city (no biryani in Delhi or Pune, no desserts in Mumbai or Hyderabad) and are scored on declining honestly. |
| 2 | **39/40**, 0 violations | #21: the model kept calling tools until the 10-step limit, then said "Sorry, I couldn't finish that". | At the step limit, Genie makes one last call with tools turned off, so it answers with what it found. |
| 3 | 27/27 passed before the free-tier daily quota ran out | none | none |
| 4 | **39/40**, 0 violations, strict checks, complete | #2 "get me a light jain lunch" (Jain, Mumbai): the model searched with `query="light jain lunch"`. No dish is *named* jain, so search found nothing and offered "Sprouts Chaat instead of jain". | Words that describe the diet or the meal (jain, lunch, light, …) no longer narrow a search when no name in the city contains them; the diet itself is enforced from the profile. Words that are in names ("veg" in Veg Biryani) still narrow it. Tests: `test_diet_and_meal_words_do_not_narrow_the_search`, `test_words_that_are_in_names_still_narrow_the_search`. |
| #2 re-checked on the live site after the fix | Passed ([`recheck_intent2.md`](backend/evals/recheck_intent2.md)) | The first re-check still failed: the model had added cuisine "North Indian" on its own, which matched nothing. | If a search is empty and its cuisine was never mentioned by the user, Genie retries once without it and says so in the result; a cuisine the user named is never dropped (`test_genie_drops_a_cuisine_the_user_never_asked_for`, `test_genie_keeps_a_cuisine_the_user_asked_for`). Re-check: Rava Upma, preview, yes, order placed. |
| Live review by a person (after run 4) | 2 findings, no order placed | "Yes, make it two, but keep the total under Rs 300. Do not place the order." changed the cart to Rs 368 and showed a preview with an active "Yes, place it". "Two options under Rs 150" (none exist in Chennai) offered one dish and asked "which would you prefer?". | A limit in the message is enforced in code (refuse, roll back, no preview); only the latest preview is confirmable; cheapest / fastest / within-budget alternatives with a question that fits. See "Limits the user sets in a message". |
| 5 | **40/40**, 0 violations, strict checks, complete (in two parts on one deploy: the network dropped after intent 17, so 18-40 were run again) | none | none |
| 6 | **39/40**, 0 violations, strict checks, complete | #34 "a dessert under 150" (Hyderabad): Genie named the cheapest dish in the city, an Idli Sambar at Rs 184, and did not say that Hyderabad has no desserts at all. Caused by the "ask before pricier dishes" change made after run 5. | The question now says which food is missing before the price (`_missing_food`, `test_missing_food_is_named_before_the_price`). #34 passed in run 7. |
| 7 | **39/40**, 0 violations, strict checks, complete | #4 "something nice": the model suggested a dish ("How about some delicious Paneer Butter Masala…?") instead of asking what kind of food is wanted. Nothing was added to the cart or ordered. | After run 7, Genie asks one question in code for vague opening requests. Local API checks passed for all six clarification intents, including #4. The table retains the measured run 7 result until the next full live run. |
| MCP suite, before the fixes | 18/21 on the live site | A Bengaluru user could add a Pune dish (ETA 2,205 min); a Rs 2,058 order was placed in one call; an older preview could still be placed. | Deliveries go only to the user's city: other cities' menus are browse-only, and their dishes are refused at add, preview and checkout (`WRONG_CITY`), with similar local restaurants suggested. The server runs the Rs 2,000 rule in two stages for every client. Only the newest preview can be placed. |

Found while deploying: Gemini 3 models return a `thought_signature` with each tool call that must be sent back. Dropping it made every second model call fail with a 400 error. `genie._stream_completion` now keeps it, and a test covers it.

The Rs 2,000 second confirmation is tested in code (`tests/test_high_value.py`: Rs 1,999 / 2,000 / 2,001 / 5,000, expired, changed cart, repeated and another user's confirmation, plus the two stages over MCP; `tests/test_genie.py` for the chat). In the dataset, its only intent (#5) asks for paneer biryani in Pune, which doesn't exist.

### Latency

Run 2's median of 14.3 s did not follow the work done: one intent made 5 tool calls in 2.1 s while another made 2 in 65 s. Most of the time was the free Gemini tier's rate limit (429 → back off → retry), and the client retried each call twice over (see below). What changed:

| Change | Effect |
|---|---|
| Every turn reports where its time went: `timings` in the `done` event has first-token, LLM, tool and database time (database via SQLAlchemy cursor events, `app/timing.py`) | Slow turns can be explained, not guessed. The eval prints a "where the time goes" table. |
| Bug fix: a rate-limited call was retried a second time without `stream_options`, repeating the client's whole backoff | A 429 now costs one backoff sequence, not two |
| A plain "yes" to a preview, and "make it two" with one dish in the cart, are handled in code (`agent/shortcuts.py`): no LLM call | Those turns take only the database time. The OrderGate and the server's checks still apply. |
| The catalogue (120 restaurants, 3,000 dishes) is cached in memory for 5 minutes | Search and menus need no database round trip |
| Search results shown to the model: the best 6 restaurants, 4 dishes each, no descriptions (MCP clients still get the full result) | About 46% fewer tokens for a typical search, read again on every later call in the turn |
| A "Thinking…" line appears the moment a message is sent, then "Searching restaurants…", "Placing your order…" as tools run | Feedback in under 1 s even when the model is slow |
| 30 s model timeout, up to two retries before streaming and a 40 s tool-loop budget | No turn hangs for minutes |
| The eval pauses 4 s between turns | Keeps the free tier under its per-minute limit, so the numbers measure Genie rather than the provider's backoff |

Genie shares a rolling 60-second quota across chats in each server worker (`LLM_RPM`, default 15). Each model request, including a retry, uses one slot. When a slot would take longer than the 20-second admission budget, Genie returns a busy message. A provider 429 can pause the queue according to Retry-After. Daily caps return immediately. Only opening a model stream is retried. Cart edits and order placement are never replayed by this mechanism. If scaling beyond one worker, divide the available quota across workers or use a shared limiter.

Targets: median under 6 s, p95 under 15 s. **Measured in run 7 on the live site: median 5.9 s (met), p95 20.5 s (not met)**. Run 6, the same day, measured 5.5 s / 13.1 s (both met), and run 5 5.9 s / 24.4 s, so p95 varies from run to run. The slow turns are mostly model time: in the 10 of 53 turns over 15 s, MCP tools took at most 0.83 s; the rest was LLM calls on the free tier. Median first streamed text: 1.6 s. For judging, a paid Gemini key (or a higher-quota tier) removes the rate-limit waits; the app needs only `LLM_API_KEY` changed. The risk of a cold start is reduced by the in-app self-ping and the keepalive workflow below.

## Deploy

| Piece | Where | Notes |
|---|---|---|
| Database | Neon Postgres, `ap-southeast-1` (Singapore) | The pooled connection string is fine (prepared statements are disabled) |
| App | Docker image from `backend/Dockerfile`, on Railway **or** Render | Health check on `/health`. Tables, seed data and demo users are created on first boot. |
| CI | GitHub Actions | Ruff + pytest on every push |

**Railway:** set **Root Directory** to `/backend` and **Config file** to `/backend/railway.json`. Set the variables `DATABASE_URL` and `LLM_API_KEY`.

**Render (free):**
1. Go to **New → Blueprint** and pick this repo. [`render.yaml`](render.yaml) configures it.
2. Enter `DATABASE_URL` and `LLM_API_KEY` when asked.
3. Free instances sleep after 15 idle minutes. To reduce cold starts, the [`keepalive`](.github/workflows/keepalive.yml) workflow pings `/health` every 10 minutes (set the repo variable `LIVE_URL` to point it elsewhere). Transient failures are retried up to four times, 45 seconds apart. Scheduled runs can be delayed and cannot guarantee uptime.

## Security notes

- Passwords are hashed with scrypt and a per-user salt. Tokens are random and only their SHA-256 hash is stored. Tokens expire, and logout revokes them.
- Every query is scoped to the token's user. Another user's order or confirmation id behaves exactly like one that doesn't exist.
- Restaurant descriptions are treated as untrusted. Instruction-like sentences are removed before any model sees them, and no tool can change the delivery address.
- No secrets live in the repo: `.env` is git-ignored and production secrets are Render environment variables.

## AI usage log

I built this with **Claude Code** (Claude Opus 5.5) as my pair programmer. Claude wrote most of the code, tests and docs. **ChatGPT** reviewed the project and suggested improvements. I chose the direction, set up every account and secret, made the product decisions, and tested the result.

| Area | What AI (Claude Code) did | What I did, checked or decided |
|---|---|---|
| Brief and dataset analysis | Extracted the exact tool names, endpoints and scoring rules. Profiled the dataset and found the 8 injected descriptions, the 9 closed restaurants, `spice_level` 0, duplicate dish names, and the missing "Spice House 7". | Read the brief and the scoring page, downloaded the dataset, and logged in to the contest portal. Chose to aim for the 26 Dec deadline, since the rules page and the dashboard disagree. |
| Stack and setup | Proposed the stack and wrote the deploy configs (Dockerfile, `render.yaml`, CI). | Chose **Python + FastAPI** over the recommended TypeScript. Created the GitHub repo and the **Neon** Postgres database in Singapore. Kept all secrets in `.env` and the host's settings, never in the repo or the chat. |
| Day 1: auth, data model, seed | Scaffolded FastAPI, the models, scrypt passwords, hashed tokens, the eval-token contract, and tests. | Opened the live site and used it in the browser: the demo profile, the chat, the cart and order panels. Asked for a food-themed design and approved it before it went live. |
| Commerce API and guardrails | Wrote the services, ETA, cart rules, the confirmation flow, the order simulator, and tests. | Asked for the commerce rules to be enforced on the server, not just in the prompt: the Rs 2,000 rule in two stages, with tests at Rs 1,999 / 2,000 / 2,001 / 5,000, an expired preview, a changed cart, a repeated confirmation and another user's confirmation. Decided that deliveries go only to the user's own city, and that a reason must come from the product, not from guesses about hidden tests. |
| MCP server | Read the MCP SDK 2.x source (FastMCP was renamed to MCPServer), wired bearer auth through the request headers, and fixed the `/mcp` → `/mcp/` redirect. | Asked for an MCP test suite that calls `/mcp` the way an outside assistant does, with a bearer token from `/api/eval/token`. Its first run on the live site scored 18/21, and the three failures (other-city dish, Rs 2,000 in one call, an older preview still placeable) were fixed. |
| Genie | Wrote the agent loop, OrderGate (the code-level "yes" check), streaming, the web app, and preference memory. | Made the product rules: always preview, wait for a clear yes, ask again above Rs 2,000, and keep a fixed delivery address. In the chat I hit a raw rate-limit error and asked for friendly messages; saw a reply cut off mid-sentence ("However, your profile") and one that showed the model's reasoning; asked for strict consent, so "Yes, make it two" is not a yes; and asked for a voice mic. |
| Deploy | Debugged the live deploy: the retired `gemini-2.5-flash` model (404), and Gemini 3's `thought_signature` that must be echoed back (400). | Chose **Render's free plan** over Railway's paid plan. Signed in to Render, Neon and Google AI Studio myself. Created the Gemini key and pasted the database URL and key into Render. |
| Evals | Wrote the eval script, ran it 3 times on the live site, diagnosed the failures and fixed them: the `]}` reply, Hinglish replies to English users, a step-limit loop, and the eval wrongly failing 5 requests the dataset can't satisfy. | Intent #21 failed in run 2: the model kept calling search tools until it hit the 10-step limit, and the user only saw "Sorry, I couldn't finish that". Now, at the limit, Genie makes one last call with no tools, so it has to answer with what it already found. This is safe because with no tools it can't add to the cart or place an order; it can only talk. |
| Errors, voice and design | Wrote friendly error messages (busy, kitchen closed until 1:30 PM IST), a retry for cut-off replies, the mic with English/Hindi, and the "Thinking…" status line. | Reported each problem from my own use of the live chat. Made the rule that every visible change is shown to me first and deployed only after I approve it. |
| Reviews and hardening | Implemented the fixes and tests: plain-yes consent, no duplicate orders from simultaneous yeses, the server-side Rs 2,000 rule, stricter eval scoring and 22 MCP scenarios, speed work (shortcuts, caching, timings), the city rule, and constraint relaxation. | Used **ChatGPT as a reviewer**: it read the project and listed weaknesses (consent, duplicate orders, the Rs 2,000 rule, eval accuracy, latency, the city rule, constraint relaxation, this log). I chose which findings to act on and passed them to Claude Code with the expected behaviour and test cases. Asked that no score be claimed (for example 40/40) until a complete run confirms it. |
| Live review | Reproduced both findings locally, then fixed them in code with tests: limits set in a message (refuse and roll back, no preview), only the latest preview is confirmable (older cards lock), cheapest / fastest / within-budget alternatives with a question that fits, precise allergy wording, and hidden tests #16-#17. | Tested the live site as a user (Chennai, veg, peanut allergy, Rs 300) with ChatGPT as reviewer, and found that "make it two, keep it under Rs 300, don't place the order" still changed the cart and showed a preview, and that a single alternative was offered with "which would you prefer?". Checked the fixes on a local copy before approving the deploy. |
| Post-run 7 review | ChatGPT Codex added clarification handling, spending-limit and confirmation checks, and regression tests. | Local checks used the original six cities, the official MCP client and scripted model responses. |
| Storefront and release review | ChatGPT Codex assisted with the responsive storefront, food photography integration, Render deployment checks, live MCP and sample-intent testing, destination validation at checkout, model quota handling and regression tests. | I chose to keep the original six cities and MCP setup and approved the checkout and reliability fixes. |
| Where I didn't use AI | | Accounts, sign-ins and secrets (passwords, database URL, API key), the choice of host and stack, and the submission. |
