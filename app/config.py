"""Runtime configuration, read once from the environment (and `.env` if present).

Nothing here decides an arm. The four-arm manipulation lives in `policy.py`;
the map from neutral arm codes (P1-P4) to policies lives in a file *outside*
the application (QUILT_ARM_MAP), written by the external randomiser.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _sqlite_abs(url: str) -> str:
    """Relative SQLite paths in .env resolve against the project root, not the current directory."""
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
    env: str = os.getenv("QUILT_ENV", "dev")
    # "tutor": adaptive tutoring product (full curriculum, adaptive difficulty, coins, lessons).
    # "trial": the pre-registered RCT instrument exactly as specified (4 arms, 10 topics, none of the above).
    mode: str = os.getenv("QUILT_MODE", "tutor")
    secret_key: str = os.getenv("QUILT_SECRET_KEY", "dev-only-insecure-secret-change-me")
    database_url: str = _sqlite_abs(os.getenv("QUILT_DATABASE_URL", "sqlite:///var/quilt.db"))
    arm_map_path: Path = _path(os.getenv("QUILT_ARM_MAP", "secrets/arm_map.json"))
    content_dir: Path = _path(os.getenv("QUILT_CONTENT_DIR", "content"))

    # LLM
    llm_provider: str = os.getenv("QUILT_LLM_PROVIDER", "stub")  # "stub" | "anthropic"
    l3_model: str = os.getenv("QUILT_L3_MODEL", "claude-opus-5-5")
    chat_model: str = os.getenv("QUILT_CHAT_MODEL", "claude-opus-5-5")
    llm_timeout: float = float(os.getenv("QUILT_LLM_TIMEOUT", "12"))

    # Execution
    grade_timeout_per_test: float = float(os.getenv("QUILT_GRADE_TIMEOUT_PER_TEST", "2"))
    grade_memory_mb: int = int(os.getenv("QUILT_GRADE_MEMORY_MB", "256"))
    pyodide_url: str = os.getenv("QUILT_PYODIDE_URL", "https://cdn.jsdelivr.net/pyodide/v0.27.7/full/")

    # Session shape
    session_minutes: int = int(os.getenv("QUILT_SESSION_MINUTES", "50"))
    session_gap_minutes: int = int(os.getenv("QUILT_SESSION_GAP_MINUTES", "30"))

    # Study schedule: immediate post-test after N practice sessions; delayed test D days later
    practice_sessions: int = int(os.getenv("QUILT_PRACTICE_SESSIONS", "6"))
    delay_days: float = float(os.getenv("QUILT_DELAY_DAYS", "14"))

    # Blinded rater view
    rater_token: str = os.getenv("QUILT_RATER_TOKEN", "")

    # Proctoring: flag (never exclude) assessments with more blur than this
    blur_flag_seconds: int = int(os.getenv("QUILT_BLUR_FLAG_SECONDS", "60"))

    @property
    def tutor(self) -> bool:
        return self.mode == "tutor"

    @property
    def is_dev(self) -> bool:
        return self.env == "dev"


settings = Settings()
