"""Companion: registry (content/pets.yaml) and affect state machine. Pure rules, authored lines, no model.

Every animation is tied to a pedagogical event. The pet never softens a gate. All species are pedagogically
identical: species changes only the artwork and the name substituted into copy.
"""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.content import get_content
from app.core.events import pet_event
from app.core.models import PetEvent
from app.core.strings import t

STATES = ("idle", "thinking", "pleased", "concerned", "proud", "resting")
_BLOCK = {"damn", "shit", "fuck", "bitch", "bastard", "crap", "dick", "piss", "cunt", "slut", "whore", "nazi"}


def species() -> list[dict]:
    return get_content().pets


def valid_species(sid: str) -> bool:
    return sid in get_content().pet_by_id


def clean_name(name: str) -> str | None:
    name = " ".join((name or "").split())
    if not (1 <= len(name) <= 20):
        return None
    if not re.fullmatch(r"[\w .'\-]+", name):
        return None
    low = re.sub(r"[^a-z]", "", name.lower())
    if any(b in low for b in _BLOCK):
        return None
    return name


def react(db: Session, learner, trigger: str, *, variant: int = 0) -> dict:
    """Map a pedagogical event to a state and an authored line. Logged."""
    pet = learner.pet_name or "Your companion"
    if trigger in ("streak", "module_complete", "gate_passed"):
        state = "proud"
        line = t({"streak": "pet.proud.streak", "module_complete": "pet.proud.module", "gate_passed": "pet.proud.gate"}[trigger], pet)
    elif trigger == "correct":
        state, line = "pleased", t("pet.pleased", pet, variant=variant)
    elif trigger == "wrong":
        state, line = "concerned", t("pet.concerned", pet)
    elif trigger == "assistant_generating":
        state, line = "thinking", t("pet.thinking", pet)
    elif trigger == "idle":
        state, line = "resting", t("pet.resting", pet)
    elif trigger == "assessment":
        state, line = "idle", ""  # neutral, non-hinting
    else:
        state, line = "idle", ""
    pet_event(db, learner.id, state, trigger)
    return {"state": state, "line": line}


def mood_history(db: Session, learner_id: int, limit: int = 30) -> list[PetEvent]:
    return db.scalars(select(PetEvent).where(PetEvent.learner_id == learner_id).order_by(PetEvent.id.desc()).limit(limit)).all()


def current_mood(db: Session, learner_id: int) -> str:
    e = db.scalars(select(PetEvent).where(PetEvent.learner_id == learner_id).order_by(PetEvent.id.desc()).limit(1)).first()
    return e.state if e else "idle"
