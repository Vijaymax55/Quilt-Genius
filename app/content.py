"""Reviewed content: concepts, problems, tests and pre-generated L1/L2/L4 text, as versioned YAML.

content/concepts/NN-slug.yaml   one file per concept
content/assessment/forms.yaml   three parallel test forms
content/surveys.yaml            self-report instruments
"""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path

import yaml
from sqlalchemy.orm import Session

from .config import settings


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


class Content:
    def __init__(self, root: Path):
        self.root = root
        self.concepts: list[dict] = []
        self.problems: dict[str, dict] = {}
        for path in sorted((root / "concepts").glob("*.yaml")):
            c = yaml.safe_load(path.read_text())
            c.setdefault("trial", True)
            c["problem_ids"] = []
            defaults = c.get("hint_defaults", {})
            for p in c["problems"]:
                p["concept"] = c["slug"]
                p["difficulty"] = int(p.get("difficulty") or min(max(int(p.get("kc_count", 1)), 1), 3))
                h = p.setdefault("hints", {})
                for key in ("l1", "l4"):          # a topic may share one reviewed L1 / L4 across its problems
                    if not h.get(key) and defaults.get(key):
                        h[key] = defaults[key]
                p["content_hash"] = _sha(p)
                self.problems[p["id"]] = p
                c["problem_ids"].append(p["id"])
            c["top_difficulty"] = max((p["difficulty"] for p in c["problems"]), default=1)
            self.concepts.append(c)
        self.concepts.sort(key=lambda c: c["order"])
        self.by_slug = {c["slug"]: c for c in self.concepts}
        forms_path = root / "assessment" / "forms.yaml"
        self.forms = yaml.safe_load(forms_path.read_text())["forms"] if forms_path.exists() else {}
        self.items = {it["id"]: it for f in self.forms.values() for it in f["items"]}
        levels_path = root / "levels.yaml"
        self.curricula_spec = yaml.safe_load(levels_path.read_text()) if levels_path.exists() else {}
        self.icons = self.curricula_spec.get("icons", {})
        for c in self.concepts:
            c["icon"] = self.icons.get(c["slug"], "box")
        lessons_path = root / "lessons.yaml"
        self.lessons = yaml.safe_load(lessons_path.read_text()) if lessons_path.exists() else {}
        surveys_path = root / "surveys.yaml"
        self.surveys = yaml.safe_load(surveys_path.read_text()) if surveys_path.exists() else {}
        self.hash = _sha([self.concepts, self.forms, self.curricula_spec])
        self._curricula: dict[str, Curriculum] = {}

    def curriculum(self, mode: str) -> "Curriculum":
        if mode not in self._curricula:
            self._curricula[mode] = Curriculum(self, mode)
        return self._curricula[mode]


class Curriculum:
    """The ordered path a learner walks in one mode: named levels (stages) of topics.
    Trial mode serves only the pre-registered topics; tutor mode serves the full path."""

    def __init__(self, content: Content, mode: str):
        spec = content.curricula_spec.get(mode) or [{"name": "Topics", "tagline": "",
                                                    "concepts": [c["slug"] for c in content.concepts]}]
        self.mode, self.levels, self.concepts = mode, [], []
        for i, lv in enumerate(spec, 1):
            members = []
            for slug in lv["concepts"]:
                c = content.by_slug.get(slug)
                if c is None or (mode == "trial" and not c["trial"]):
                    continue
                c = {**c, "level_index": i, "level_name": lv["name"]}
                members.append(c)
                self.concepts.append(c)
            self.levels.append({"index": i, "name": lv["name"], "tagline": lv.get("tagline", ""),
                                "concepts": [c["slug"] for c in members]})
        self.by_slug = {c["slug"]: c for c in self.concepts}

    def after(self, slug: str) -> dict | None:
        idx = [c["slug"] for c in self.concepts].index(slug)
        return self.concepts[idx + 1] if idx + 1 < len(self.concepts) else None

    def level_of(self, slug: str) -> dict:
        return self.levels[self.by_slug[slug]["level_index"] - 1]


@lru_cache(maxsize=1)
def get_content() -> Content:
    return Content(settings.content_dir)


def get_curriculum() -> Curriculum:
    return get_content().curriculum(settings.mode)


def public_tests(problem: dict) -> list[dict]:
    """Tests as shipped to the browser. Never includes the reference solution."""
    return [{k: t.get(k) for k in ("name", "description", "setup", "check", "expect")} for t in problem["tests"]]


def sync_to_db(db: Session, content: Content | None = None) -> None:
    """Upsert concepts and problems from YAML into the database (idempotent)."""
    from .models import Concept, Problem
    content = content or get_content()
    for c in content.concepts:
        row = db.get(Concept, c["slug"]) or Concept(id=c["slug"])
        row.order_index, row.slug, row.display_name = c["order"], c["slug"], c["display_name"]
        db.merge(row)
    db.flush()
    for p in content.problems.values():
        row = db.get(Problem, p["id"]) or Problem(id=p["id"])
        row.concept_id = p["concept"]
        row.title = p["title"]
        row.prompt_md = p["prompt"]
        row.starter_code = p.get("starter", "")
        row.reference_solution = p["solution"]
        row.tests_json = public_tests(p)
        row.kc_count = p.get("kc_count", 1)
        row.ref_solution_lines = sum(1 for ln in p["solution"].splitlines() if ln.strip())
        row.has_edge_case = bool(p.get("has_edge_case", False))
        row.content_hash = p["content_hash"]
        db.merge(row)
    db.commit()
