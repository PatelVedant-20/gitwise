"""Application settings, read only from environment variables (and a local .env file)."""

from functools import lru_cache
from typing import Annotated, Literal

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    # The first file that exists wins per key; real environment variables beat both.
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"), env_file_encoding="utf-8", extra="ignore"
    )

    env: Literal["development", "test", "production"] = "development"

    database_url: str = "postgresql+asyncpg://gitwise:gitwise@localhost:5433/gitwise"
    redis_url: str = "redis://localhost:6379/0"

    # Shared with NextAuth, which signs the session JWT. Empty means "not configured":
    # every token is then rejected rather than verified against an empty key.
    auth_secret: SecretStr = SecretStr("")
    # Fernet key (urlsafe base64, 32 bytes) used to encrypt GitHub access tokens.
    fernet_key: SecretStr = SecretStr("")
    # Optional. Without it GitHub allows 60 requests an hour per IP.
    github_token: SecretStr = SecretStr("")

    # Comma separated list, for example "http://localhost:3000,https://app.example.com".
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:3000"]

    max_repo_size_mb: int = 50
    max_repo_files: int = 5000
    # Cap on the downloaded archive and on the bytes written when it is extracted.
    # Larger than MAX_REPO_SIZE_MB because GitHub reports the compressed git size.
    max_extracted_mb: int = 200

    # History analysis reads each commit's changed files, one request per commit.
    # This caps how many of the most recent commits are read (the weekly counts need none).
    commit_detail_limit: int = 100
    # Pages of 100 commits listed for the history window.
    commit_history_pages: int = 5

    # Imports per user per UTC day.
    daily_import_quota: int = 10
    # Requests per user per minute.
    import_rate_limit: int = 5
    chat_rate_limit: int = 20
    explain_rate_limit: int = 20
    # The most prompt tokens (estimated as characters / 4) one chat request may use, and the
    # shares of it that the chat history and the repository summary may take.
    chat_prompt_tokens: int = 16_000
    chat_history_tokens: int = 2_000
    chat_summary_tokens: int = 600
    # The repository summary prompt: its whole size, and how much README may go into it.
    # Kept small on purpose: it runs once per repository on the free tier.
    summary_prompt_tokens: int = 2500
    summary_readme_chars: int = 6000
    # The most file text (characters) one explanation prompt carries.
    explain_file_chars: int = 12000
    # Requests per user per minute, shared by the tree, file, graph and analysis reads.
    read_rate_limit: int = 120
    # Analysis re-runs per user per hour: each one calls GitHub.
    analysis_rate_limit: int = 5

    # --- LLM and embeddings (free tiers; nothing here may need billing) ---
    gemini_api_key: SecretStr = SecretStr("")
    groq_api_key: SecretStr = SecretStr("")
    # LiteLLM model ids, for example "gemini/gemini-2.5-flash". Empty means "not configured".
    llm_model: str = ""
    llm_fallback: str = ""
    embed_model: str = ""
    llm_timeout_seconds: float = 60.0
    llm_max_output_tokens: int = 1024
    # Texts per embedding request (the Gemini batch endpoint accepts up to 100).
    embed_batch_size: int = 50
    # Most chunks embedded per repository (0 = no cap). Source goes first, then docs, then
    # examples; the rest stay searchable by words. About a day of the free daily quota.
    embed_max_chunks: int = 900
    # Test files are stored and searchable by words but are not embedded.
    embed_skip_tests: bool = True
    # Tries per batch when the provider answers 429 or is briefly down, and the longest pause.
    embed_max_attempts: int = 4
    # A batch that has to wait for a free slot in our own limits sleeps up to this long before
    # the job pauses (a minute's limit refills in at most a minute). Longer waits, such as the
    # daily limit, pause the job and show a resume time.
    embed_inline_wait_seconds: float = 65.0
    embed_backoff_cap_seconds: float = 30.0
    # When the free quota runs out the job pauses and retries. This many pauses (at most
    # 30 minutes each) are allowed before the job gives up: 96 is about two days.
    embed_max_pauses: int = 96
    # Per provider limits, sized below the Google AI Studio and Groq free tiers. 0 = no limit.
    # Check them against the current quota pages before relying on them: they change.
    gemini_chat_rpm: int = 10
    gemini_chat_rpd: int = 250
    gemini_chat_tpm: int = 250_000
    gemini_embed_rpm: int = 100
    gemini_embed_rpd: int = 1000
    gemini_embed_tpm: int = 30_000
    groq_rpm: int = 30
    groq_rpd: int = 1000
    groq_tpm: int = 12_000
    # Local cross-encoder reranker (needs `uv sync --extra rerank`). Off unless enabled; when it
    # is off or cannot load, results keep the fused search order.
    rerank_enabled: bool = False
    rerank_model: str = ""
    # How many chunks go to the model at the end, and the most prompt text they may add up to
    # (tokens, estimated as characters / 4).
    rerank_top_n: int = 10
    # How many of the fused search results the model scores. It costs about 0.1 s per chunk on
    # a laptop CPU, so a smaller number is faster and may miss a good chunk ranked lower.
    rerank_candidates: int = 30
    rerank_max_tokens: int = 12_000
    rerank_timeout_seconds: float = 15.0
    # Tracing is off unless both keys are set.
    langfuse_public_key: str = ""
    langfuse_secret_key: SecretStr = SecretStr("")
    langfuse_host: str = ""

    @field_validator("cors_origins", mode="before")
    @classmethod
    def split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @property
    def is_production(self) -> bool:
        return self.env == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
