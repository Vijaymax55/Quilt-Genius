"""Versioned content: manifest, items, gates, assessments, rubrics, instruments, pets.

The content version hash covers every file under content/ that v2 reads; it is stamped on every attempt.
"""
from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

import yaml

from app.core.config import settings

ITEM_TYPES = {"predict_output", "trace_state", "explain_plain", "find_defect", "fix_defect", "write_code",
              "choose_shape", "write_spec", "review_generated"}
CODE_TYPES = {"fix_defect", "write_code", "write_spec"}
JUDGED_TYPES = {"explain_plain", "find_defect", "choose_shape", "review_generated"}

# Required fields: common to all items, then per type.
COMMON = ["id", "type", "module", "topic", "difficulty", "prompt"]
PRACTICE_EXTRA = ["hints", "questions", "worked_example"]
BY_TYPE = {
    "predict_output": ["code", "answer"],
    "trace_state": ["code", "trace"],
    "explain_plain": ["code", "rubric", "model_answer"],
    "find_defect": ["code", "defect_line", "rubric", "model_answer"],
    "fix_defect": ["starter", "solution", "tests"],
    "write_code": ["starter", "solution", "tests"],
    "choose_shape": ["choices", "answer", "rubric", "model_answer"],
    "write_spec": ["tests", "solution"],
    "review_generated": ["variants", "defective", "rubric", "model_answer"],
}
V2_PATHS = ["manifest.yaml", "items", "gates", "assessments", "rubrics", "concepts/M", "instruments.yaml", "pets.yaml"]


class ContentError(ValueError):
    pass


def validate_item(it: dict, *, practice: bool = True, where: str = "") -> list[str]:
    errs = []
    for f in COMMON:
        if it.get(f) in (None, ""):
            errs.append(f"{where}{it.get('id', '?')}: missing {f}")
    t = it.get("type")
    if t not in ITEM_TYPES:
        errs.append(f"{where}{it.get('id', '?')}: unknown type {t!r}")
        return errs
    for f in BY_TYPE[t] + (PRACTICE_EXTRA if practice else []):
        if it.get(f) in (None, "", [], {}):
            errs.append(f"{where}{it['id']}: missing {f}")
    if practice and isinstance(it.get("hints"), dict):
        for k in ("conceptual", "locational", "specific"):
            if not it["hints"].get(k):
                errs.append(f"{where}{it['id']}: hints.{k} missing")
    if practice and isinstance(it.get("worked_example"), dict) and not it["worked_example"].get("steps"):
        errs.append(f"{where}{it['id']}: worked_example.steps missing")
    if t == "trace_state" and isinstance(it.get("trace"), dict) and not it["trace"].get("vars"):
        errs.append(f"{where}{it['id']}: trace.vars missing")
    for test in it.get("tests") or []:
        for k in ("name", "check"):
            if k not in test:
                errs.append(f"{where}{it['id']}: test missing {k}")
    return errs


class Content:
    def __init__(self, root: Path):
        self.root = root
        self.errors: list[str] = []
        self.manifest = yaml.safe_load((root / "manifest.yaml").read_text())
        self.item_floor = int(self.manifest.get("item_floor", settings.module_item_floor))
        self.modules: list[dict] = []
        self.topics: dict[str, dict] = {}
        for ch in self.manifest["chapters"]:
            for m in ch["modules"]:
                m = {**m, "chapter": ch["id"], "chapter_title": ch["title"]}
                m["topic_ids"] = [t["id"] for t in m["topics"]]
                self.modules.append(m)
                for i, t in enumerate(m["topics"]):
                    note = root / "concepts" / m["id"] / f"{t['id']}.md"
                    self.topics[t["id"]] = {**t, "module": m["id"], "index": i,
                                            "note": note.read_text().strip() if note.exists() else ""}
        self.module_by_id = {m["id"]: m for m in self.modules}
        self.module_order = [m["id"] for m in self.modules]
        self.items: dict[str, dict] = {}
        self.by_topic: dict[str, list[dict]] = {t: [] for t in self.topics}
        for path in sorted((root / "items").rglob("*.yaml")):
            it = yaml.safe_load(path.read_text()) or {}
            self.errors += validate_item(it, practice=True, where=f"{path.relative_to(root)}: ")
            if it.get("topic") not in self.topics:
                self.errors.append(f"{path.relative_to(root)}: topic {it.get('topic')!r} not in manifest")
                continue
            it["context_default"] = "comprehension" if it.get("comprehension_gate") else "practice"
            self.items[it["id"]] = it
            self.by_topic[it["topic"]].append(it)
        for lst in self.by_topic.values():
            lst.sort(key=lambda i: (bool(i.get("comprehension_gate")), i["difficulty"], i["id"]))
        self.gates: dict[str, list[dict]] = {}
        for path in sorted((root / "gates").glob("*.yaml")):
            g = yaml.safe_load(path.read_text())
            for it in g.get("items", []):
                self.errors += validate_item(it, practice=False, where=f"{path.relative_to(root)}: ")
                self.items[it["id"]] = {**it, "context_default": "gate"}
            self.gates[g["module"]] = [self.items[it["id"]] for it in g.get("items", [])]
        self.assessments: dict[str, dict] = {}
        for path in sorted((root / "assessments").glob("*.yaml")):
            a = yaml.safe_load(path.read_text())
            for form, items in a["forms"].items():
                for it in items:
                    self.errors += validate_item(it, practice=False, where=f"{path.relative_to(root)}[{form}]: ")
                    self.items[it["id"]] = {**it, "context_default": a["kind"]}
            self.assessments[a["kind"]] = a
        self.rubrics = {p.stem: yaml.safe_load(p.read_text()) for p in sorted((root / "rubrics").glob("*.yaml"))}
        for it in self.items.values():
            if it.get("rubric") and it["rubric"] not in self.rubrics:
                self.errors.append(f"{it['id']}: unknown rubric {it['rubric']}")
        self.instruments = yaml.safe_load((root / "instruments.yaml").read_text())["instruments"]
        _pets = yaml.safe_load((root / "pets.yaml").read_text())
        self.pets = _pets["species"]
        self.pet_expressions = _pets.get("expressions", ["happy"])
        self.pet_by_id = {p["id"]: p for p in self.pets}
        self.hash = self._hash()

    def _hash(self) -> str:
        h = hashlib.sha256()
        for p in sorted(self.root.rglob("*")):
            rel = str(p.relative_to(self.root))
            if p.is_file() and any(rel.startswith(v) for v in V2_PATHS):
                h.update(rel.encode())
                h.update(p.read_bytes())
        return h.hexdigest()

    # -------------------------------------------------------------- helpers ---
    def module_of_topic(self, topic: str) -> dict:
        return self.module_by_id[self.topics[topic]["module"]]

    def practice_items(self, topic: str) -> list[dict]:
        return [i for i in self.by_topic.get(topic, []) if not i.get("comprehension_gate")]

    def comprehension_item(self, topic: str) -> dict | None:
        return next((i for i in self.by_topic.get(topic, []) if i.get("comprehension_gate")), None)

    def next_module(self, module_id: str) -> str | None:
        i = self.module_order.index(module_id)
        return self.module_order[i + 1] if i + 1 < len(self.module_order) else None

    def has_content(self, module_id: str) -> bool:
        return any(self.by_topic[t] for t in self.module_by_id[module_id]["topic_ids"])

    def summary(self) -> dict:
        return {"modules": len(self.modules), "topics": len(self.topics), "items": len(self.items)}


@lru_cache(maxsize=1)
def get_content() -> Content:
    return Content(settings.content_dir)


def public_item(it: dict) -> dict:
    """What the browser may see. Never the solution, answer, model answer, hints or defect line."""
    keep = ("id", "type", "module", "topic", "prompt", "code", "starter", "traceback", "choices", "variants")
    out = {k: it[k] for k in keep if k in it}
    if it["type"] == "trace_state":
        out["trace"] = {"after_line": it["trace"]["after_line"], "vars": list(it["trace"]["vars"].keys())}
    if it.get("tests"):
        out["tests"] = [{k: t.get(k) for k in ("name", "description", "inputs", "setup", "check", "expect")} for t in it["tests"]]
    return out
