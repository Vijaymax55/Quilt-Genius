"""Runtime configuration, read once from the environment (and `.env` if present).

Secrets (OPENAI_API_KEY) are read from the environment only, never logged, never sent to the browser.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]   # repository root (app/core/config.py)
load_dotenv(ROOT / ".env")


def _sqlite_abs(url: str) -> str:
    if url.startswith("sqlite:///") and not url.startswith("sqlite:////"):
        return "sqlite:///" + str(ROOT / url[len("sqlite:///"):])
    return url


def _path(value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else ROOT / p


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    env: str = os.getenv("QUILT_ENV", "dev")  # dev | test | pilot | trial
    secret_key: str = os.getenv("QUILT_SECRET_KEY", "dev-only-insecure-secret-change-me")
    database_url: str = _sqlite_abs(os.getenv("QUILT_DATABASE_URL", "sqlite:///var/quilt.db"))
    content_dir: Path = _path(os.getenv("QUILT_CONTENT_DIR", "content"))
    host: str = os.getenv("QUILT_HOST", "127.0.0.1")
    port: int = int(os.getenv("QUILT_PORT", "8765"))
    base_url: str = os.getenv("QUILT_BASE_URL", "")

    # AI provider, server-side only and never named in the UI:
    #   "local"  a small model on this machine through Ollama (default; no key, nothing leaves the machine)
    #   "openai" the hosted API: set OPENAI_API_KEY in .env (the one place the key lives) when a server needs it
    #   "stub"   offline and deterministic (tests)
    llm_provider: str = os.getenv("QUILT_LLM_PROVIDER", "local")
    local_llm_url: str = os.getenv("QUILT_LOCAL_LLM_URL", "http://127.0.0.1:11434")
    local_model: str = os.getenv("QUILT_LOCAL_MODEL", "qwen3.5:9b")
    local_timeout: float = float(os.getenv("QUILT_LOCAL_TIMEOUT", "45"))     # first call loads the model
    chat_wait: float = float(os.getenv("QUILT_CHAT_WAIT", "15"))              # the longest a learner waits; then the prepared step
    judge_wait: float = float(os.getenv("QUILT_JUDGE_WAIT", "20"))            # the same limit for marking written answers
    openai_api_key: str = field(default=os.getenv("OPENAI_API_KEY", ""), repr=False)
    judge_model: str = os.getenv("OPENAI_JUDGE_MODEL") or "gpt-5.5-2026-04-23"
    chat_model: str = os.getenv("OPENAI_CHAT_MODEL") or "gpt-5.5-2026-04-23"
    llm_timeout: float = float(os.getenv("QUILT_LLM_TIMEOUT", "12"))        # conversational help
    judge_timeout: float = float(os.getenv("QUILT_JUDGE_TIMEOUT", "30"))    # marking: accuracy over speed
    judge_reasoning: str = os.getenv("QUILT_JUDGE_REASONING", "medium")
    chat_reasoning: str = os.getenv("QUILT_CHAT_REASONING", "low")
    chat_turns_per_item: int = int(os.getenv("QUILT_CHAT_TURNS_PER_ITEM", "6"))
    chat_turns_per_session: int = int(os.getenv("QUILT_CHAT_TURNS_PER_SESSION", "40"))
    weekly_token_budget: int = int(os.getenv("QUILT_WEEKLY_TOKEN_BUDGET", "200000"))

    # Execution
    grade_timeout_per_test: float = float(os.getenv("QUILT_GRADE_TIMEOUT_PER_TEST", "2"))
    grade_memory_mb: int = int(os.getenv("QUILT_GRADE_MEMORY_MB", "256"))
    pyodide_url: str = os.getenv("QUILT_PYODIDE_URL", "https://cdn.jsdelivr.net/pyodide/v0.27.7/full/")

    # Study protocol
    module_item_floor: int = int(os.getenv("QUILT_MODULE_ITEM_FLOOR", "10"))
    advance_streak: int = 3   # solved alone, in a row, at the same level
    advance_solved: int = 6   # or this many solved in all
    skip_cost: int = 30
    delayed_test_days: int = int(os.getenv("QUILT_DELAYED_TEST_DAYS", "21"))
    inactive_reminder_days: int = 7
    idle_stop_seconds: int = 90

    # Email: "console" prints to the server log (local); "smtp" uses the SMTP_* variables.
    email_backend: str = os.getenv("QUILT_EMAIL_BACKEND", "console")
    smtp_host: str = os.getenv("SMTP_HOST", "")
    smtp_port: int = int(os.getenv("SMTP_PORT", "587"))
    smtp_user: str = os.getenv("SMTP_USER", "")
    smtp_password: str = field(default=os.getenv("SMTP_PASSWORD", ""), repr=False)
    email_from: str = os.getenv("QUILT_EMAIL_FROM") or "quilt@localhost"
    # Email is used only for sign-in codes. Study reminder emails stay off unless explicitly enabled.
    study_emails: bool = _bool("QUILT_STUDY_EMAILS", False)
    contact_email: str = os.getenv("QUILT_CONTACT_EMAIL") or os.getenv("QUILT_EMAIL_FROM") or "research@quilt.local"
    otp_minutes: int = 10
    otp_max_attempts: int = 5

    consent_version: str = "2.0"

    @property
    def is_dev(self) -> bool:
        return self.env in {"dev", "test"}

    @property
    def is_test(self) -> bool:
        return self.env == "test"

    @property
    def use_stub_llm(self) -> bool:
        return self.is_test or self.llm_provider == "stub"


settings = Settings()


def check_startup() -> None:
    """Fail fast on missing configuration (except in test mode, which uses the stub client)."""
    if settings.llm_provider not in ("local", "openai", "stub"):
        raise RuntimeError("QUILT_LLM_PROVIDER must be local, openai or stub.")
    if settings.llm_provider == "openai" and not settings.is_test and not settings.openai_api_key:
        raise RuntimeError("OPENAI_API_KEY is not set. Put it in .env (gitignored) or set QUILT_LLM_PROVIDER=local.")
    if not settings.is_dev and settings.secret_key.startswith("dev-only"):
        raise RuntimeError("QUILT_SECRET_KEY must be set outside dev.")
