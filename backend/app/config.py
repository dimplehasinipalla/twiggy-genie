"""Settings read from environment variables (and a local .env file in development)."""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent  # backend/
DATA_DIR = Path(os.getenv("DATA_DIR", BASE_DIR / "data"))

# Postgres in production (Neon), SQLite file for local development.
# An empty value (e.g. a blank variable on the host) also means the local SQLite file.
DATABASE_URL = os.getenv("DATABASE_URL") or f"sqlite:///{BASE_DIR / 'twiggy.db'}"

# How long a bearer token stays valid.
TOKEN_TTL_HOURS = int(os.getenv("TOKEN_TTL_HOURS", "168"))  # 7 days for normal logins
EVAL_TOKEN_TTL_HOURS = int(os.getenv("EVAL_TOKEN_TTL_HOURS", "720"))  # 30 days for test users

# Comma-separated list of frontend origins allowed to call the API from a browser.
CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",") if o.strip()]
