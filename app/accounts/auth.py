"""Accounts: email + password (Argon2), password reset by emailed link, consent, withdrawal, randomisation."""
from __future__ import annotations

import hashlib
import json
import random
import secrets
import uuid
from datetime import timedelta
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import now
from app.core.models import Consent, Learner, PasswordReset

ph = PasswordHasher()
_COMMON = None


def common_passwords() -> set[str]:
    global _COMMON
    if _COMMON is None:
        p = Path(__file__).resolve().parents[1] / "data" / "common_passwords.txt"
        _COMMON = {ln.strip().lower() for ln in p.read_text().splitlines() if ln.strip()} if p.exists() else set()
    return _COMMON


def password_problem(pw: str, email: str = "") -> str | None:
    if len(pw) < 10:
        return "Use at least 10 characters."
    low = pw.lower()
    if low in common_passwords() or (email and low == email.lower()) or len(set(low)) < 4:
        return "That password is too common. Try a short phrase you'll remember."
    return None


def normalise_email(e: str) -> str:
    return (e or "").strip().lower()


def valid_email(e: str) -> bool:
    return "@" in e and "." in e.split("@")[-1] and 3 <= len(e) <= 254 and " " not in e


def clean_person_name(n: str) -> str | None:
    n = " ".join((n or "").split())
    import re
    return n if 1 <= len(n) <= 60 and re.fullmatch(r"[^\W\d_][\w .'\-]*", n) else None


def create_learner(db: Session, email: str, password: str, first_name: str = "", last_name: str = "") -> Learner:
    """Everyone gets the full adaptive product (help that fades). Onboarding is one step: pick and name a companion.
    Research participation is a separate, optional choice made later (see join_study)."""
    l = Learner(pseudo_id=str(uuid.uuid4()), email=normalise_email(email), password_hash=ph.hash(password),
                first_name=first_name or None, last_name=last_name or None, arm="B", onboarding_step=5)
    db.add(l)
    db.flush()
    return l


def authenticate(db: Session, email: str, password: str) -> Learner | None:
    l = db.scalar(select(Learner).where(Learner.email == normalise_email(email)))
    if l is None:
        ph.hash(password)  # equalise timing
        return None
    try:
        ph.verify(l.password_hash, password)
    except VerifyMismatchError:
        return None
    if ph.check_needs_rehash(l.password_hash):
        l.password_hash = ph.hash(password)
    return l


def _otp_hash(learner_id: int, code: str) -> str:
    return hashlib.sha256(f"{settings.secret_key}|{learner_id}|{code}".encode()).hexdigest()


def start_reset(db: Session, email: str) -> str | None:
    """Email a 6-digit one-time code (valid 10 minutes, 5 tries). Returns the code (for tests) or None.
    The response to the user is identical whether or not the account exists."""
    l = db.scalar(select(Learner).where(Learner.email == normalise_email(email)))
    if l is None or l.withdrawn_at:
        return None
    for old in db.scalars(select(PasswordReset).where(PasswordReset.learner_id == l.id, PasswordReset.used_at.is_(None))).all():
        old.used_at = now()  # only the newest code works
    code = f"{secrets.randbelow(1_000_000):06d}"
    db.add(PasswordReset(learner_id=l.id, token_hash=_otp_hash(l.id, code), attempts=0,
                         expires_at=now() + timedelta(minutes=settings.otp_minutes)))
    from app.research.scheduling import send_email
    send_email(db, to=l.email, kind="password_reset", learner_id=l.id, subject=f"Your Quilt code: {code}",
               body=f"Your one-time code is {code}\n\nIt works for {settings.otp_minutes} minutes. "
                    "If you didn't ask to change your password, ignore this email.")
    return code


def finish_reset(db: Session, email: str, code: str, password: str) -> tuple[Learner | None, str | None]:
    l = db.scalar(select(Learner).where(Learner.email == normalise_email(email)))
    r = None if l is None else db.scalars(select(PasswordReset).where(PasswordReset.learner_id == l.id,
                                                                       PasswordReset.used_at.is_(None))
                                          .order_by(PasswordReset.id.desc()).limit(1)).first()
    if r is None or r.expires_at < now():
        return None, "That code has expired. Ask for a new one."
    if r.attempts >= settings.otp_max_attempts:
        return None, "Too many wrong codes. Ask for a new one."
    if not secrets.compare_digest(r.token_hash, _otp_hash(l.id, (code or "").strip())):
        r.attempts += 1
        return None, "That code isn't right. Check the email and try again."
    l.password_hash = ph.hash(password)
    r.used_at = now()
    return l, None


def join_study(db: Session, learner: Learner, ip: str) -> None:
    record_consent(db, learner, ip)
    learner.research_choice = "joined"


def decline_study(db: Session, learner: Learner) -> None:
    if learner.research_choice != "joined":
        learner.research_choice = "declined"


def leave_study(db: Session, learner: Learner, ip: str) -> None:
    """Leave the research study but keep the account: data is no longer used for research."""
    db.add(Consent(learner_id=learner.id, version=settings.consent_version, action="leave", ip=ip[:64]))
    learner.consent_version = None
    learner.research_choice = "left"


def record_consent(db: Session, learner: Learner, ip: str, action: str = "agree") -> None:
    db.add(Consent(learner_id=learner.id, version=settings.consent_version, action=action, ip=ip[:64]))
    if action == "agree":
        learner.consent_version = settings.consent_version
    else:
        learner.withdrawn_at = now()


# ------------------------------------------------------------ randomisation ---

def stratum_of(profile: dict) -> str:
    exp = profile.get("prior_programming", "none")
    exp = "low" if exp in ("none", "tutorial") else "high"
    ai = profile.get("ai_use_frequency", "never")
    ai = "low" if ai in ("never", "monthly") else "high"
    return f"prog_{exp}|ai_{ai}"


def randomise(db: Session, learner: Learner, block_size: int = 4) -> str:
    """Stratified permuted-block allocation to Arm A or B, server-side after the pre-test.
    Deterministic given the secret key and the learner's position in its stratum, so it is reproducible for audit.
    Arm C participants are enrolled separately (assessment-only) and never pass through here."""
    if learner.arm:
        return learner.arm
    learner.stratum = stratum_of(learner.profile_json or {})
    pos = db.scalar(select(func.count()).select_from(Learner).where(Learner.stratum == learner.stratum,
                                                                    Learner.arm.in_(("A", "B")))) or 0
    block = pos // block_size
    rng = random.Random(hashlib.sha256(f"{settings.secret_key}|{learner.stratum}|{block}".encode()).hexdigest())
    arms = ["A", "B"] * (block_size // 2)
    rng.shuffle(arms)
    learner.arm = arms[pos % block_size]
    return learner.arm


def export_learner(db: Session, learner: Learner) -> dict:
    """The learner's own data export (Settings)."""
    from app.core.models import APPEND_ONLY
    out = {"account": {"pseudo_id": learner.pseudo_id, "email": learner.email, "first_name": learner.first_name,
                       "last_name": learner.last_name, "research_study": learner.research_choice, "created_at": str(learner.created_at),
                       "pet": {"species": learner.pet_species, "name": learner.pet_name}, "profile": learner.profile_json}}
    for cls in APPEND_ONLY:
        if hasattr(cls, "learner_id"):
            rows = db.scalars(select(cls).where(cls.learner_id == learner.id)).all()
            out[cls.__tablename__] = [{c.name: (str(getattr(r, c.name)) if getattr(r, c.name) is not None else None)
                                       for c in cls.__table__.columns if c.name not in ("ip",)} for r in rows]
    return json.loads(json.dumps(out, default=str))
