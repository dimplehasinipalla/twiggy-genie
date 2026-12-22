# Twiggy Genie

Order food from any AI assistant over MCP, or from Twiggy's own chat, Genie, safely.

> "order something spicy under Rs 300 that arrives in 30 minutes, no peanuts, I'm vegetarian"

Three pieces in one FastAPI service:

1. **Twiggy Commerce API**: restaurants, menus, carts and orders, with an order-status simulator. It's seeded from the contest dataset (120 restaurants, 3,000 dishes, ids unchanged).
2. **Twiggy MCP server**: remote Streamable HTTP at **`/mcp`** with a bearer token per user, exposing `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order` and `cancel_order` (plus `get_profile`, `update_cart_item` and `clear_cart`).
3. **Genie**: a web chat agent on the same MCP tools. It streams replies, shows every tool call, keeps a live cart panel, and pushes live order tracking.

**Live:** https://twiggy-genie-sczc.onrender.com: the web app is at `/`, the MCP server at [`/mcp`](https://twiggy-genie-sczc.onrender.com/mcp), and the API docs at [`/docs`](https://twiggy-genie-sczc.onrender.com/docs).

> Hosted on Render's free plan. If the first request is slow (up to about 50 s), the instance was waking up; a keep-alive ping runs every 10 minutes.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the diagram, data model and trade-offs.

## Feature status

| Requirement | Status | Where |
|---|---|---|
| M1 Auth and profile (signup, login, logout, profile with address, diet, allergens, budget; per-user data) | ✅ | `routers/auth.py`, `security.py` |
| M2 Commerce API (filters for cuisine, veg, price, rating, spice and ETA; ETA = prep + distance-based travel; menus; carts; lifecycle simulator; closed restaurants refused) | ✅ | `services/`, `routers/commerce.py` |
| M3 MCP server (8 tools, typed input and output schemas, per-user bearer auth, `place_order` needs a valid unexpired confirmation id) | ✅ | `mcp_server.py` |
| M4 Genie (multi-turn edits, one clarifying question when ambiguous, always previews and waits for "yes") | ✅ | `agent/`, `static/` |
| M5 Guardrails in code (allergens, diet, second confirmation above Rs 2,000, injected restaurant text ignored) | ✅ | `guardrails.py`, `services/orders.py`, `agent/policy.py` |
| M6 Evals (25+ intents end to end: success, violations, tool calls, latency, cost) | ✅ script; results below | `evals/run_evals.py` |
| G1 Streaming replies with a readable tool-call trace | ✅ | `/api/chat` SSE, web app |
| G2 Preference memory from past orders ("your usual from …?") | ✅ | `services/preferences.py`, MCP `get_usual_orders`, Genie prompt |
| G3 Live order tracking pushed into the chat (SSE) | ✅ | `/api/orders/{id}/events` |
| Bonus: voice ordering (speech in and out) | ✅ (Chrome/Edge, Web Speech API) | `static/app.js` |
| Bonus: Hinglish | ✅ (prompt; replies in the user's language) | `agent/genie.py` |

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

### The ordering flow over MCP

1. `search_restaurants` / `get_menu`: only dishes that are safe for the user are offered; unsafe ones are marked `allowed: false` with a reason.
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
python -m pytest                        # 67 tests: API, guardrails, MCP, agent (with a scripted fake LLM)
python scripts/mcp_smoke.py http://127.0.0.1:8000
python evals/run_evals.py --base-url http://127.0.0.1:8000 --limit 40
```

## Evals (M6)

`evals/run_evals.py` runs each intent end to end against a live server:
1. It creates a fresh user with the intent's profile.
2. It sends the request to Genie and, if Genie shows a preview, replies "yes" like a user would (twice for the Rs 2,000 case).
3. It checks the real cart and orders from the API against the intent's `expect` block.

**Task success** means every expectation holds and there are no violations. **Constraint violations** counts allergen or diet breaks, totals over budget, and orders placed without the user's yes.

Run against the **live site** with `gemini-3.5-flash-lite` on the free tier. The full per-intent table is in [`backend/evals/results.md`](backend/evals/results.md).

| Metric (latest complete run, 40 intents) | Value |
|---|---|
| Task success | **39/40 (98%)** |
| Constraint violations (allergen, diet, budget, order without a yes) | **0** |
| Average tool calls per intent | 3.1 |
| Latency per turn (median / p95) | 14.3 s / 53.3 s, on Render's free CPU |
| Cost | $0.19 for all 40 intents (≈ $0.005 per intent) |

**What the evals found, and what changed:**

| Run | Result | What failed | Fix |
|---|---|---|---|
| 1 | 34/40, 0 violations | #35 replied just `]}`. #15, #20 and #29 answered English in Hinglish. 5 intents counted as failures when nothing in the dataset fits them. | Retry a reply that has no words (`_is_real_reply`). Reply in the user's own language. The eval now checks feasibility: 5 intents are impossible in their city (no biryani in Delhi or Pune, no desserts in Mumbai or Hyderabad) and are scored on declining honestly. |
| 2 | **39/40**, 0 violations | #21: the model kept calling tools until the 10-step limit, then said "Sorry, I couldn't finish that". | At the step limit, Genie makes one last call with tools turned off, so it answers with what it found. |
| 3 | 27/27 passed before the free-tier daily quota ran out | none | none |

Found while deploying: Gemini 3 models return a `thought_signature` with each tool call that must be sent back. Dropping it made every second model call fail with a 400 error. `genie._stream_completion` now keeps it, and a test covers it.

The Rs 2,000 second confirmation is tested in code (`tests/test_high_value.py`: Rs 1,999 / 2,000 / 2,001 / 5,000, expired, changed cart, repeated and another user's confirmation, plus the two stages over MCP; `tests/test_genie.py` for the chat). In the dataset, its only intent (#5) asks for paneer biryani in Pune, which doesn't exist.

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
3. Free instances sleep after 15 idle minutes. To prevent that, the [`keepalive`](.github/workflows/keepalive.yml) workflow pings `/health` every 10 minutes (set the repo variable `LIVE_URL` to point it elsewhere). You can also use an external pinger such as cron-job.org.

## Security notes

- Passwords are hashed with scrypt and a per-user salt. Tokens are random and only their SHA-256 hash is stored. Tokens expire, and logout revokes them.
- Every query is scoped to the token's user. Another user's order or confirmation id behaves exactly like one that doesn't exist.
- Restaurant descriptions are treated as untrusted. Instruction-like sentences are removed before any model sees them, and no tool can change the delivery address.
- No secrets live in the repo: `.env` is git-ignored and production secrets are Railway variables.

## AI usage log

I built this with **Claude Code** (Claude Opus 5.5) as my pair programmer. Claude wrote most of the code, tests and docs. I chose the direction, set up every account and secret, made the product decisions, and tested the result.

| Area | What AI (Claude Code) did | What I did, checked or decided |
|---|---|---|
| Brief and dataset analysis | Extracted the exact tool names, endpoints and scoring rules. Profiled the dataset and found the 8 injected descriptions, the 9 closed restaurants, `spice_level` 0, duplicate dish names, and the missing "Spice House 7". | Read the brief and the scoring page, downloaded the dataset, and logged in to the contest portal. Chose to aim for the 26 Dec deadline, since the rules page and the dashboard disagree. |
| Stack and setup | Proposed the stack and wrote the deploy configs (Dockerfile, `render.yaml`, CI). | Chose **Python + FastAPI** over the recommended TypeScript. Created the GitHub repo and the **Neon** Postgres database in Singapore. Kept all secrets in `.env` and the host's settings, never in the repo or the chat. |
| Day 1: auth, data model, seed | Scaffolded FastAPI, the models, scrypt passwords, hashed tokens, the eval-token contract, and tests. | *(add what you reviewed or tested, e.g. signing up and logging in on the live site)* |
| Commerce API and guardrails | Wrote the services, ETA, cart rules, the confirmation flow, the order simulator, and tests. | *(add what you checked, e.g. that a peanut dish is refused for a peanut-allergic user)* |
| MCP server | Read the MCP SDK 2.x source (FastMCP was renamed to MCPServer), wired bearer auth through the request headers, and fixed the `/mcp` → `/mcp/` redirect. | *(add how you tried it, e.g. MCP Inspector with a token from `/api/eval/token`)* |
| Genie | Wrote the agent loop, OrderGate (the code-level "yes" check), streaming, the web app, and preference memory. | Made the product rules: always preview, wait for a clear yes, ask again above Rs 2,000, and keep a fixed delivery address. *(add anything you tried in the chat)* |
| Deploy | Debugged the live deploy: the retired `gemini-2.5-flash` model (404), and Gemini 3's `thought_signature` that must be echoed back (400). | Chose **Render's free plan** over Railway's paid plan. Signed in to Render, Neon and Google AI Studio myself. Created the Gemini key and pasted the database URL and key into Render. |
| Evals | Wrote the eval script, ran it 3 times on the live site, diagnosed the failures and fixed them: the `]}` reply, Hinglish replies to English users, a step-limit loop, and the eval wrongly failing 5 requests the dataset can't satisfy. | *(in your own words: the failure you'll talk about in the walkthrough, e.g. #21, and why the fix is safe)* |
| Where I didn't use AI | | Accounts, sign-ins and secrets (passwords, database URL, API key), the choice of host and stack, and the submission. |
