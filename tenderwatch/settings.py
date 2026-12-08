"""Runtime settings, read from the environment and the project's .env file."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    database_url: str = "postgresql+psycopg://tenderwatch:change-me@127.0.0.1:5433/tenderwatch"
    test_database_url: str | None = None
    data_root: Path = ROOT
    batch_size: int = 500
    mask_salt: str = ""  # HMAC key for masked identifiers (docs/ethics.md)

    # LLM explainer (ADR 0010). Local Ollama by default; the packet has no identifiers.
    explain_model: str = "ollama_chat/qwen3:4b-instruct-2507-q4_K_M"
    explain_api_base: str = "http://127.0.0.1:11434"
    explain_timeout_s: float = 300.0
    explain_num_ctx: int = 4096
    explain_max_tokens: int = 450
    explain_keep_alive: str = "10m"
    explain_seed: int = 20261207
    explain_think: bool | None = None  # set False for hybrid-thinking models (Ollama `think`)

    # Live pipeline, review cards and watch (ADR 0012). Never the eval database.
    tw_env: str = "eval"  # eval | live: the live API mounts the review, job and watch routes
    live_database_url: str | None = None  # must name a database ending in `_live`
    live_data_dir: Path = ROOT / "data" / "live"
    live_console_url: str = "http://127.0.0.1:8011"  # links in review cards
    review_secret: str = ""  # HMAC key for review-card links
    review_cards_per_run: int = 5
    review_token_days: int = 14
    tw_telegram_chat_id: str = ""  # handed to n8n with each batch; never in workflow JSON


@lru_cache
def get_settings() -> Settings:
    return Settings()
