# Twiggy Genie: architecture

## Diagram

```mermaid
flowchart LR
    subgraph Clients
        UI["Genie web app<br/>(HTML/JS, served by the backend)"]
        EXT["Claude Desktop / Cursor /<br/>MCP Inspector / hidden tests"]
    end

    subgraph Backend["FastAPI app (one Render web service)"]
        REST["REST API<br/>/api/auth, /api/me, /api/restaurants,<br/>/api/cart, /api/orders, /api/eval/token"]
        MCP["MCP server<br/>/mcp (Streamable HTTP)<br/>bearer auth"]
        GENIE["Genie agent<br/>/api/chat (SSE)<br/>OrderGate"]
        SVC["Service layer<br/>catalog · cart · orders"]
        GR["Guardrails<br/>diet · allergens · Rs 2,000 ·<br/>injection cleaning"]
        SIM["Order simulator<br/>(time-based)"]
    end

    LLM[("LLM<br/>OpenAI-compatible API<br/>(Gemini 3.5 Flash-Lite by default)")]
    DB[("Neon Postgres")]

    UI -->|REST + SSE| REST
    UI -->|chat SSE| GENIE
    EXT -->|MCP tools| MCP
    GENIE -->|tool calls| MCP
    GENIE <-->|chat completions| LLM
    REST --> SVC
    MCP --> SVC
    SVC --> GR
    SVC --> SIM
    SVC --> DB
```

There are three surfaces: REST for the web app, MCP for any assistant, and chat for Genie. They all call **one service layer**, and every rule lives there. Whether an order comes from Claude Desktop, from Genie, or from a curl call, it goes through the same checks.

## Request paths

**An external assistant orders over MCP.**
`POST /mcp` with `Authorization: Bearer tg_…`
→ `MCPEndpoint` checks the token (401 if it's bad)
→ the MCP SDK validates the arguments against the tool's input schema
→ the tool resolves the token to a `User` and calls `services.cart.add_to_cart(db, user, …)`
→ the guardrails check diet, allergens and that the restaurant is open
→ the reply is typed JSON (`structuredContent`), or `isError` with a readable reason.

**Genie orders.**
`POST /api/chat`
→ load the chat history and the OrderGate state
→ handle unambiguous shortcuts or give the model the 13 MCP tool schemas
→ for each tool call: `OrderGate.check()` → `mcp.call_tool()` (the same registry as `/mcp`) → `OrderGate.record_tool()`
→ stream every step to the browser as SSE (text, status, each tool call and its result with its duration, cart, order)
→ save the history.

Genie handles common vague openers, simple quantity edits, card selections and clear confirmations in code. All commerce actions still go through OrderGate and MCP. The final chat event includes `can_confirm` so the web app can hide checkout when the latest question concerns a different action. The browser builds its cards and the "Genie activity" panel from the tool results it was sent, so what the user sees is what the tools returned, not a summary written by the model.

## Data model

```mermaid
erDiagram
    users ||--o{ api_tokens : has
    users ||--o{ cart_items : "has (one cart)"
    users ||--o{ order_confirmations : gets
    users ||--o{ orders : places
    users ||--o{ chat_sessions : chats
    restaurants ||--o{ dishes : serves
    dishes ||--o{ cart_items : in
    order_confirmations ||--o| orders : "used by"
    orders ||--o{ order_items : contains
    restaurants ||--o{ orders : fulfils
```

| Table | Key columns | Notes |
|---|---|---|
| `users` | email, password_hash (scrypt), city, lat/lng, diet, allergens (JSON), default_budget, is_eval | Eval users have no password and can only use their token. |
| `api_tokens` | user_id, **token_hash** (SHA-256), expires_at | The raw token is never stored. Logout deletes the row. |
| `restaurants` | id `R001…`, city, cuisine, lat/lng, rating, open_hours, is_open, description | Seeded from the dataset with ids unchanged. `description` is untrusted. |
| `dishes` | id `D0001…`, restaurant_id, veg_type, jain_friendly, spice_level, allergens, price, prep_minutes | Seeded; ids unchanged. |
| `cart_items` | user_id, dish_id, quantity, unique (user, dish) | A user's cart is just their rows, from one restaurant only. |
| `order_confirmations` | id `cnf_…`, user_id, **cart_hash**, total, expires_at, used_at | Issued by `preview_order`, spent by `place_order`. |
| `orders` | id `TG-…`, user_id, confirmation_id (unique), status, total, eta, delivery address snapshot, placed_at | The status is derived from time (see the simulator). |
| `order_items` | order_id, dish_id, name, unit_price, quantity | A snapshot, so later price changes don't rewrite past orders. |
| `chat_sessions` | user_id, messages (JSON), gate (JSON) | Genie's history plus the confirmation state. |

## The rules and where they live

| Rule | Where it's enforced | Why there |
|---|---|---|
| Never add a dish with the user's allergen or outside their diet | `guardrails.dish_violations`, called by `cart.add_to_cart`. Re-checked in `checkout_lines` at preview and at place. | Server-side, so it holds for every client. Re-checking catches a profile edited after the dish went into the cart. |
| No order without a preview the user approved | `orders.place_order` requires a confirmation that belongs to this user, is unused and unexpired (10 min), and matches the **current cart hash** covering dishes, quantities, prices, address, city and coordinates. Placement reloads the profile under the user row lock on PostgreSQL. | A rule that lives only in the prompt can be skipped by a hallucinating or prompt-injected model. Code can't be talked out of it. |
| Consent comes from the user's own message | `agent/policy.OrderGate`: `place_order` only after the preview was shown in an *earlier* turn **and** the current message is a plain yes. "yes but make it two" doesn't count. | The MCP server can't know what the user said; only the chat can. |
| Ask again above Rs 2,000 | Server, two stages: the first `place_order` for a total above Rs 2,000 records stage one (`high_value_acks`) and refuses with the exact total, *whatever flags it sends*; only a later call with `confirm_high_value=true` places it. Genie: the gate sends that flag only after **two separate plain yeses**. | Two layers: the server holds every MCP client to two calls; the gate ties each call to a real user message. |
| Only a plain yes is consent | `policy.is_affirmative`: the whole message must be a yes ("Yes, make it two" is not). | Stops a change or a question being read as approval. |
| No duplicate orders | `place_order` claims the confirmation with one conditional UPDATE and locks the user's row; `orders.confirmation_id` is UNIQUE; only the newest preview can be placed. | Simultaneous yeses give exactly one order. |
| Soft preferences are relaxed only by the user | `relax.alternatives` never considers unsafe, closed or other-city dishes; `OrderGate.check` blocks `add_to_cart` in a turn whose search found no exact match | Choosing a dearer, slower or different dish is the user's call, and a model could otherwise widen its own search and add something silently. |
| Closed restaurants can't take orders | `cart._check_dish_can_be_ordered` (on add, preview and place) | |
| Deliveries only within the user's city | `catalog.search_restaurants` searches the user's city; `catalog.get_menu` marks other cities' menus BROWSE ONLY; `cart._check_dish_can_be_ordered` refuses other-city dishes on add, preview and place (`WRONG_CITY`) and names similar local restaurants (`catalog.similar_in_city`) | The address can't change, so a dish from another city could never arrive. |
| Injected restaurant text is ignored | `guardrails.sanitize_description` strips instruction-like sentences and sets `description_flagged`. There is no tool that changes the address. The confirmation flow can't be skipped. | Defence in depth: even if a model believes the injection, it has no tool to act on it. |
| Every cart and order belongs to one user | All queries filter by `user_id`. Another user's order or confirmation id looks the same as a non-existent one (404 / `CONFIRMATION_INVALID`). | No data leaks between users. |

## How Genie decides to ask or act

Genie checks the entire opening message for vague requests in English or Hinglish. For a quantity alone it checks the cart first. A later message can refer to a previous suggestion, so the model receives the conversation history when context is needed.

- **Ask one question** when the request names no food at all ("something nice") or refers to something that doesn't exist ("make it two" with an empty cart).
- **Act** whenever there's enough to search on. Filters come from the words: "spicy" → `min_spice 3`, "under Rs 300" → `max_price` plus a check on the cart total, "in 30 minutes" → `max_eta_minutes`. Where the user didn't say, Genie picks the best rated and fastest dish rather than asking.
- Search only returns dishes that are safe for the user, and reports how many it hid (`hidden_for_profile`). When nothing is safe, Genie can say why and offer alternatives instead of guessing.
- **A limit the user sets is one rule for every client.** `services/limits.py` saves it (table `spending_limits`); the cart and order services check it, so chat, the web cart's buttons and MCP all refuse a change that takes the total over it, and previews or orders above it. Only the user changes it (chat, the cart's limit control, `set_spending_limit`); an order clears it.
- **When nothing matches, offer trade-offs and let the user choose.** `services/relax.py` ranks the safe dishes in the user's city by how far they miss each soft preference (budget, time, spice, cuisine, dish, rating) and returns a best overall option plus "keep your X" / "closest to your X" options. Hard rules (allergens, diet, closed, city) are never relaxed: those dishes are never candidates. `OrderGate` blocks any `add_to_cart` in that turn, so giving up a preference is always the user's decision.

## The order simulator

Status is a **pure function of the time since the order was placed**:

```
PLACED (0) → ACCEPTED (1 min) → PREPARING (2 min) → OUT_FOR_DELIVERY (2 + prep min) → DELIVERED (ETA)
```

One simulated minute lasts `SIM_SECONDS_PER_MINUTE` real seconds (2 by default, so a 35-minute delivery plays out in about 70 s). Reading an order brings its stored status up to date. There's no background worker and no timers to lose on a restart. Cancelling is allowed only in PLACED and ACCEPTED, before the kitchen starts cooking.

## ETA

`ETA = prep_minutes + travel`, where `travel = ceil(haversine_km / 20 km/h × 60) + 5 min pickup/drop`. For a cart, the prep time is that of the slowest dish.

## Trade-offs

| Decision | Why | Cost |
|---|---|---|
| One FastAPI service hosts the API, `/mcp`, Genie and the web page | One deploy, one URL, one auth system. The agent calls MCP tools in-process (no network hop). | Can't scale the pieces separately. That's fine at this size. |
| The web UI is plain HTML/JS, not Next.js | No Node toolchain, no second host, nothing to build. It still streams, shows tool calls, the cart and tracking. | Less component structure than React. |
| Genie calls the MCP tools **in-process** by default (`GENIE_MCP_URL` switches to a real HTTP MCP client) | Same registry, schemas and validation as `/mcp`, with nothing to misconfigure on the host | The default path skips the HTTP transport (the hidden tests and `scripts/mcp_smoke.py` exercise it). |
| Stateless Streamable HTTP with JSON responses | Survives restarts and works behind any proxy, with no sticky sessions | No server-initiated messages over MCP. Order tracking uses a REST SSE stream instead. |
| Opaque DB-backed tokens instead of JWT | Can be revoked instantly (logout) and are easy to reason about | One indexed DB lookup per request |
| `create_all` on startup, no Alembic | Zero-step deploys while the schema changes daily | A schema change to an existing table needs a manual migration. Alembic would be the next step. |
| Only `is_open` blocks ordering; `open_hours` is shown but not enforced | Matches the dataset README ("is_open: false must not take orders") and keeps tests deterministic at any time of day | A restaurant marked open outside its hours can still take orders. |
| Deliveries go only to the user's city. Search covers that city only; `get_menu` for another city's restaurant works but is marked BROWSE ONLY (every dish `allowed=false`); `add_to_cart`, `preview_order` and `place_order` all refuse other-city dishes (`WRONG_CITY`) and name similar restaurants in the user's city | A Chennai user can't get food delivered from Bengaluru, and cross-city ETAs came out at 2,000+ minutes. Browsing stays possible because a user may ask about a specific place by name. | An agent can't order for a different address; that would need a delivery-address change, which the contract doesn't have |
| A plain "yes" and "make it N" are handled in code, without an LLM call | They are the most common follow-ups and have one right answer; skipping the model makes them instant and exact | Any other wording goes to the model as before |
| The catalogue is cached in memory (5 min) | It doesn't change while the app runs; search and menus then cost no database round trip | A catalogue edit shows up within 5 minutes, not at once |
| No delivery fee | "Under Rs 300" stays unambiguous: total = food | |
| Any OpenAI-compatible LLM | Switch Gemini, Groq or OpenRouter with env vars. Cost is computed from real token usage. | Provider quirks are handled in `agent/llm.py` and `genie._stream_completion`: tool-call streaming by id or index, schema subsets, and Gemini 3 thought signatures, which must be echoed back with each tool call. |

## Code map

```
backend/app/
  main.py            app setup: routers, /mcp route, error handler, static UI, startup seed
  config.py db.py    settings, engine (SQLite locally, Postgres/Neon in production)
  models.py          all tables
  security.py        scrypt passwords, opaque tokens
  profiles.py        diet / allergen / city normalisation
  guardrails.py      diet + allergen rules, Rs 2,000 limit, injection cleaning
  geo.py             haversine, ETA
  services/          catalog.py · cart.py · orders.py (+ simulator) · relax.py (alternatives) · suggestions.py
  mcp_server.py      the MCP tools and the /mcp ASGI endpoint
  agent/             genie.py (loop) · policy.py (OrderGate) · shortcuts.py (yes / card add) · llm.py · tools.py
  routers/           auth, eval token, commerce REST, chat
  static/            the Genie web app (plain HTML/CSS/JS, no build step; drawings are inline SVG)
backend/evals/run_evals.py   M6 eval script
backend/evals/mcp_scenarios.py   22 MCP integration scenarios (raw JSON-RPC)
backend/evals/hidden_tests.py    18 hidden-test style checks with the official MCP SDK client
backend/scripts/mcp_smoke.py end-to-end MCP check with the official client
backend/tests/               pytest suite (unit + API + MCP + agent with a fake LLM)
```
