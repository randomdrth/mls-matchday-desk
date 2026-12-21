from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # League
    league_code: str = "mls"
    league_display_name: str = "MLS"

    # Data
    data_dir: Path = Path("data")
    runs_dir: Path = Path("runs")

    # LLM
    model_small: str = "qwen3.5:4b"
    model_large: str = "qwen3.5:9b"
    embed_model: str = "nomic-embed-text"
    model_think: bool = False
    num_ctx: int = 8192

    # Verify-revise loop (off until the 2x2 experiment shows it helps)
    loop_enabled: bool = False
    max_revise_rounds: int = Field(default=2, ge=0)

    # Database
    database_url: str = "postgresql://matchday:matchday@localhost:5433/matchday"

    # Ollama
    ollama_base_url: str = "http://localhost:11434"

    # Static demo site
    site_dir: Path = Path("site")
    repo_url: str = "https://github.com/randomdrth/mls-matchday-desk"
    # Fixture id for the overview's "Start here" link. Must have a demo run with a
    # human-labeled miss. Empty: pick by rule (see site/build.py start_here).
    site_start_here: str = "vzqoYzGJMa"

    # Tracing
    tracing: str = "false"

    # Stretch: hosted model budget guard
    budget_usd: float | None = None
    anthropic_api_key: str | None = None
    openai_api_key: str | None = None


settings = Settings()
