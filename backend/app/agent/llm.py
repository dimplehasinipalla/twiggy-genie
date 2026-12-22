"""The LLM behind Genie, reached through the OpenAI-compatible chat API.

Gemini, Groq, OpenRouter and OpenAI all speak this API, so switching provider
is three environment variables, no code change:

    LLM_BASE_URL  e.g. https://generativelanguage.googleapis.com/v1beta/openai/
    LLM_API_KEY   the provider's key
    LLM_MODEL     e.g. gemini-3.5-flash-lite

Cost is computed from token usage and the prices you set (USD per million tokens),
so the eval report shows real numbers for the model you actually use.
"""

import os
from dataclasses import dataclass

from openai import AsyncOpenAI

# gemini-2.5-flash was retired; 3.5 Flash-Lite is stable, and its price matches the cost defaults below.
DEFAULT_MODEL = "gemini-3.5-flash-lite"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"


@dataclass(frozen=True)
class LLMConfig:
    base_url: str
    api_key: str
    model: str
    input_usd_per_mtok: float
    output_usd_per_mtok: float

    @property
    def configured(self) -> bool:
        return bool(self.api_key)


def load_config() -> LLMConfig:
    return LLMConfig(
        base_url=os.getenv("LLM_BASE_URL") or GEMINI_URL,
        api_key=os.getenv("LLM_API_KEY", ""),
        model=os.getenv("LLM_MODEL") or DEFAULT_MODEL,
        input_usd_per_mtok=float(os.getenv("LLM_INPUT_USD_PER_MTOK", "0.30")),
        output_usd_per_mtok=float(os.getenv("LLM_OUTPUT_USD_PER_MTOK", "2.50")),
    )


def make_client(config: LLMConfig) -> AsyncOpenAI:
    # Free tiers answer "429: slow down" when several requests arrive in the same minute.
    # The SDK backs off (honouring Retry-After) and retries, so short bursts never reach the user.
    # 30 s per call instead of 60: a stuck call fails fast and Genie recovers.
    return AsyncOpenAI(base_url=config.base_url, api_key=config.api_key, timeout=30, max_retries=3)


def cost_usd(config: LLMConfig, input_tokens: int, output_tokens: int) -> float:
    return (input_tokens * config.input_usd_per_mtok + output_tokens * config.output_usd_per_mtok) / 1_000_000


# Keys every provider accepts in a function's parameter schema. Pydantic emits more
# (title, anyOf for optionals, defaults...) and some providers reject those.
_KEEP = {"type", "description", "properties", "required", "enum", "items", "minimum", "maximum"}


def to_llm_schema(schema: dict) -> dict:
    """Simplify a JSON schema from MCP into the subset all OpenAI-compatible providers accept."""
    if "anyOf" in schema:
        # `str | None` becomes anyOf[string, null]: keep the non-null branch (the field is optional anyway).
        options = [s for s in schema["anyOf"] if s.get("type") != "null"]
        merged = {**(options[0] if options else {}), **{k: v for k, v in schema.items() if k != "anyOf"}}
        return to_llm_schema(merged)
    out = {k: v for k, v in schema.items() if k in _KEEP}
    if "exclusiveMinimum" in schema:
        out["minimum"] = schema["exclusiveMinimum"]
    if "properties" in out:
        out["properties"] = {name: to_llm_schema(s) for name, s in out["properties"].items()}
    if "items" in out:
        out["items"] = to_llm_schema(out["items"])
    if out.get("type") == "object" and "properties" not in out:
        out["properties"] = {}
    return out
