# Twiggy Genie

Order food from any AI assistant over MCP. Three pieces:

1. **Twiggy Commerce API**: restaurants, menus, carts, orders and an order-status simulator (FastAPI + Postgres).
2. **Twiggy MCP server**: remote Streamable HTTP at `/mcp`, with a bearer token per user. *(Day 3)*
3. **Genie**: a web chat agent that uses the same MCP tools. *(Day 4)*

## Feature status

| Item | Status |
|---|---|
| M1 Auth and profile (signup, login, logout, `GET/PATCH /api/me`) | ✅ done |
| `POST /api/eval/token` (test-token contract) | ✅ done |
| Dataset seeded (120 restaurants, 3,000 dishes, ids unchanged) | ✅ done |
| M2 Commerce API (search, ETA, menus, carts, order lifecycle) | ⏳ next |
| M3 MCP server | ⏳ |
| M4 Genie agent | ⏳ |
| M5 Guardrails | ⏳ |
| M6 Evals | ⏳ |

## Run locally

Requires Python 3.12.

```powershell
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
copy .env.example .env          # leave DATABASE_URL empty to use a local SQLite file
uvicorn app.main:app --reload
```

On startup the API creates its tables and loads `backend/data/*.json`. Open http://127.0.0.1:8000/docs for the interactive API docs.

Run the tests:

```powershell
cd backend
python -m pytest
```

## Deploy

| Piece | Where | Notes |
|---|---|---|
| Database | Neon Postgres, region `ap-southeast-1` (Singapore) | Direct (non-pooled) connection string |
| Backend | Railway, Southeast Asia region, built from `backend/Dockerfile` | Health check on `/health`; tables and seed are created on first boot |
| CI | GitHub Actions (`.github/workflows/ci.yml`) | Ruff + pytest on every push |

Railway service settings: **Root Directory** `/backend`, **Config file** `/backend/railway.json`.
Variables: `DATABASE_URL` (from Neon) and `CORS_ORIGINS` (the Genie URL, once it exists).

## Getting a test token

`POST /api/eval/token` creates a **fresh user** with the given profile and returns a bearer token for that user:

```bash
curl -X POST http://127.0.0.1:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
# -> {"token": "tg_..."}
```

- `diet`: `veg` | `jain` | `eggetarian` | `nonveg`
- `allergens`: any of `dairy`, `gluten`, `soy`, `peanut`, `tree_nut`, `egg`, `shellfish` (common synonyms like "peanuts", "milk" and "nuts" are accepted)
- `city`: one of Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune
- `budget`: optional, defaults to 500

Send the token as `Authorization: Bearer <token>`. It works on every `/api` route and on `/mcp`. Eval users are delivered to their city's centre.

## Auth design (short)

- Passwords are hashed with **scrypt** (Python standard library), with a random salt per user.
- Tokens are random opaque strings (`tg_…`). Only their SHA-256 hash is stored, so a database leak does not leak usable tokens. Tokens expire (7 days for logins, 30 days for eval tokens) and logout deletes them.
- The same `user_from_token` function authenticates both the REST API and the MCP server, so every cart and order is tied to exactly one user.

## AI usage log

| Day | What AI helped with | What I checked or changed myself |
|---|---|---|
| 21 Dec | Scaffolding the FastAPI app, models, auth and tests with Claude Code | *(fill in)* |
