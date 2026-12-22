"""AI integration (a local model through Ollama, or the OpenAI API): exactly three uses.

1. SOLO judge (temperature 0, Structured Outputs, pinned model, cached, every call persisted).
2. Conversational help, constrained by tier in the system prompt AND validated server-side after generation:
   code-shaped text at tier >= 3 is rejected, regenerated once, then replaced by the authored hint.
   "I'm stuck" nudges are PREPARED in the background while the learner reads the question (one per item and tier,
   shared, validated, cached in judge_cache), so asking for help feels instant; anything else is generated live.
3. write_spec: generate code from the learner's specification so it can be run against the assertions.

Never sent: names, emails, IPs. Only the pseudonymous id, code and response text.
The provider is chosen in .env (QUILT_LLM_PROVIDER) and never shown to learners. The OpenAI key, when used, is read from
the environment (config.settings) and never logged or exposed to the browser. The local provider sends nothing off the machine.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import now
from app.core.models import JudgeCache, JudgedResponse, LLMCall

log = logging.getLogger("quilt.llm")
JUDGE_PROMPT_VERSION = "judge-1.1"
CHAT_PROMPT_VERSION = "chat-1.0"
SOLO_LEVELS = ["prestructural", "unistructural", "multistructural", "relational"]

JUDGE_SCHEMA = {
    "name": "solo_judgement",
    "strict": True,
    "schema": {"type": "object", "additionalProperties": False,
               "required": ["solo_level", "justification", "confidence"],
               "properties": {"solo_level": {"type": "string", "enum": SOLO_LEVELS},
                              "justification": {"type": "string"},
                              "confidence": {"type": "number"}}},
}


# ---------------------------------------------------------------- client ---

class _Breaker:
    """Circuit breaker: after 3 consecutive failures, skip the API for 60 s and serve authored fallbacks."""
    def __init__(self):
        self.fails, self.open_until = 0, 0.0

    def allow(self) -> bool:
        return time.monotonic() >= self.open_until

    def ok(self):
        self.fails = 0

    def fail(self):
        self.fails += 1
        if self.fails >= 3:
            self.open_until = time.monotonic() + 60


breaker = _Breaker()
_client = None


def client():
    global _client
    if _client is None:
        from openai import OpenAI
        _client = OpenAI(api_key=settings.openai_api_key, timeout=settings.llm_timeout, max_retries=0)
    return _client


@dataclass
class Completion:
    text: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: int


class LLMUnavailable(RuntimeError):
    pass


def _local_call(messages: list[dict], *, temperature: float, response_format, max_tokens: int, timeout: float) -> Completion:
    """One call to the local model through Ollama's chat API. Structured output uses the same JSON schema as OpenAI;
    thinking is switched off so small models answer quickly."""
    import httpx
    body = {"model": settings.local_model, "messages": messages, "stream": False, "think": False, "keep_alive": "30m",
            "options": {"temperature": temperature, "num_predict": max_tokens}}
    if response_format and response_format.get("type") == "json_schema":
        body["format"] = response_format["json_schema"]["schema"]
    t0 = time.monotonic()
    r = httpx.post(settings.local_llm_url.rstrip("/") + "/api/chat", json=body, timeout=timeout)
    if r.status_code == 501 and "format" in body:          # model without structured output: plain JSON mode
        body["format"] = "json"
        r = httpx.post(settings.local_llm_url.rstrip("/") + "/api/chat", json=body, timeout=timeout)
    r.raise_for_status()
    d = r.json()
    text = re.sub(r"<think>.*?</think>", "", (d.get("message") or {}).get("content") or "", flags=re.S).strip()
    return Completion(text, "local:" + settings.local_model, int(d.get("prompt_eval_count") or 0),
                      int(d.get("eval_count") or 0), int((time.monotonic() - t0) * 1000))


def _is_reasoning(model: str) -> bool:
    return model.startswith(("gpt-5", "o1", "o3", "o4"))


def _call(messages: list[dict], *, model: str, temperature: float, response_format=None, max_tokens=400,
          retries: int = 2, reasoning: str | None = None, timeout: float | None = None) -> Completion:
    """One chat-completions call with retry + exponential backoff and a circuit breaker.
    GPT-5-family models take reasoning_effort and max_completion_tokens and do not accept temperature;
    the effort level is pinned in config and recorded, which is our reproducibility control for them."""
    if settings.use_stub_llm:
        raise LLMUnavailable("stub")
    if not breaker.allow():
        raise LLMUnavailable("circuit_open")
    delay, last = 0.25, None
    for attempt in range(retries + 1):
        t0 = time.monotonic()
        try:
            if settings.llm_provider == "local":
                c = _local_call(messages, temperature=temperature, response_format=response_format, max_tokens=max_tokens,
                                timeout=max(timeout or 0, settings.local_timeout))
                breaker.ok()
                return c
            kw = {"model": model, "messages": messages}
            if _is_reasoning(model):
                kw["max_completion_tokens"] = max_tokens + 2000  # room for hidden reasoning tokens
                kw["reasoning_effort"] = reasoning or "low"
            else:
                kw["temperature"] = temperature
                kw["max_tokens"] = max_tokens
            if response_format:
                kw["response_format"] = response_format
            r = client().with_options(timeout=timeout or settings.llm_timeout).chat.completions.create(**kw)
            breaker.ok()
            u = r.usage
            return Completion(r.choices[0].message.content or "", r.model, getattr(u, "prompt_tokens", 0),
                              getattr(u, "completion_tokens", 0), int((time.monotonic() - t0) * 1000))
        except Exception as e:  # noqa: BLE001  (never log the request: it could carry the key in headers)
            last = type(e).__name__
            if attempt < retries:
                time.sleep(delay)
                delay *= 2
    breaker.fail()
    raise LLMUnavailable(last or "error")


def _record(db: Session | None, learner_id, purpose, model, ok, degraded=None, rejections=0, c: Completion | None = None):
    if db is None:
        return
    db.add(LLMCall(learner_id=learner_id, purpose=purpose, model=(c.model if c else model), ok=ok, degraded=degraded,
                   validator_rejections=rejections, prompt_tokens=c.prompt_tokens if c else 0,
                   completion_tokens=c.completion_tokens if c else 0, latency_ms=c.latency_ms if c else 0))


def tokens_this_week(db: Session, learner_id: int) -> int:
    from datetime import timedelta
    since = now() - timedelta(days=7)
    return db.scalar(select(func.coalesce(func.sum(LLMCall.prompt_tokens + LLMCall.completion_tokens), 0))
                     .where(LLMCall.learner_id == learner_id, LLMCall.created_at >= since)) or 0


def over_budget(db: Session, learner_id: int) -> bool:
    over = tokens_this_week(db, learner_id) >= settings.weekly_token_budget
    if over:
        log.warning("ADMIN ALERT: learner %s over weekly token budget", learner_id)
    return over


# ----------------------------------------------------------------- judge ---

def normalise(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def cache_key(item_id: str, rubric_version: str, text: str) -> str:
    return hashlib.sha256(json.dumps([item_id, rubric_version, JUDGE_PROMPT_VERSION, normalise(text)]).encode()).hexdigest()


def heuristic_judge(item: dict, text: str) -> dict:
    """Deterministic offline judge (tests, stub mode, and API failure). Overlap with the model answer's content words."""
    stop = set("the a an and or of to is it in on for with that this be by as at are was if its from then than so".split())
    model = {w for w in normalise(item.get("model_answer", "")).split() if w not in stop and len(w) > 2}
    words = [w for w in normalise(text).split() if w not in stop]
    if not words:
        return {"solo_level": "prestructural", "justification": "No answer.", "confidence": 1.0}
    overlap = len(model & set(words)) / max(1, len(model))
    purpose = any(w in words for w in ("because", "so", "purpose", "used", "calculates", "computes", "builds", "tracks", "since", "cause", "cannot", "needs"))
    if (overlap >= 0.45 and len(words) >= 6) or (overlap >= 0.3 and purpose and len(words) >= 6):
        lvl = "relational"
    elif overlap >= 0.25:
        lvl = "multistructural"
    elif overlap > 0.05:
        lvl = "unistructural"
    else:
        lvl = "prestructural"
    return {"solo_level": lvl, "justification": f"heuristic overlap {overlap:.2f}", "confidence": 0.5}


def judge(db: Session, learner, item: dict, text: str, field: str, rubric: dict) -> dict:
    rubric_version = str(rubric.get("version", "0"))
    key = cache_key(item["id"], rubric_version, text)
    cached = db.get(JudgeCache, key)
    raw, model, c, source = None, settings.judge_model, None, "llm"
    if cached:
        result, model, source = cached.response_json, cached.model, "cache"
    else:
        levels = "\n".join(f"- {k}: {v}" for k, v in rubric.get("levels", {}).items())
        sys_prompt = (
            "You are a strict, consistent assessor applying the SOLO taxonomy to a learner's free-text answer about "
            f"Python code. You are judging {rubric.get('judges', field)}.\nLevels:\n{levels}\n"
            "Judge only the learner's text against the code, task and reference answer. Do not reward length. "
            "Return JSON only.")
        user = json.dumps({"task": item["prompt"], "code": item.get("code") or item.get("starter") or "",
                           "reference_answer": item.get("model_answer", ""), "learner_answer": text[:4000]})
        try:
            if not text.strip():
                raise LLMUnavailable("empty")
            c = _call([{"role": "system", "content": sys_prompt}, {"role": "user", "content": user}],
                      model=settings.judge_model, temperature=0, reasoning=settings.judge_reasoning,
                      timeout=settings.judge_timeout,
                      response_format={"type": "json_schema", "json_schema": JUDGE_SCHEMA}, max_tokens=300)
            raw, model = c.text, c.model
            result = json.loads(c.text)
            if result.get("solo_level") not in SOLO_LEVELS:
                raise ValueError("bad level")
            db.add(JudgeCache(cache_key=key, response_json=result, model=model))
            _record(db, learner.id, "judge", model, True, c=c)
        except Exception as e:  # noqa: BLE001
            result = heuristic_judge(item, text)
            model, source = "heuristic-v1", "fallback"
            raw = json.dumps(result)
            _record(db, learner.id, "judge", settings.judge_model, False, degraded=str(e)[:40] if not settings.use_stub_llm else "stub")
    db.add(JudgedResponse(learner_id=learner.id, item_id=item["id"], field=field, raw_text=text, model=model,
                          prompt_version=JUDGE_PROMPT_VERSION, rubric_version=rubric_version,
                          solo_level=result["solo_level"], justification=result.get("justification", ""),
                          confidence=float(result.get("confidence", 0)), raw_response=raw or json.dumps(result),
                          latency_ms=c.latency_ms if c else 0, prompt_tokens=c.prompt_tokens if c else 0,
                          completion_tokens=c.completion_tokens if c else 0, cache_key=key, cached=source == "cache"))
    db.flush()
    return {**result, "model": model, "source": source}


# -------------------------------------------------------- chat validator ---

CODE_PATTERNS = [
    r"```", r"^\s{4,}\S", r"^\s*(def|class|for|while|if|elif|else|try|except|with|import|from|return)\b.*[:)]?\s*$",
    r"\b\w+\s*=\s*[^=\s].*", r"\bprint\s*\(", r"\w+\([^)]*\)\s*$", r"^\s*>>>",
    r"\b(def|lambda)\s+\w*", r"\[\s*\w+\s+for\s+\w+\s+in\b",
]


def has_code(text: str) -> bool:
    for line in text.splitlines():
        for p in CODE_PATTERNS:
            if re.search(p, line):
                return True
    return False


def reveals_solution(text: str, solution: str) -> bool:
    sol_lines = [normalise(ln) for ln in (solution or "").splitlines() if len(normalise(ln)) >= 8]
    t = normalise(text)
    return any(s in t for s in sol_lines)


def validate(text: str, tier: int, solution: str) -> str | None:
    """Return a rejection reason, or None if the response may be shown."""
    if reveals_solution(text, solution):
        return "reveals_solution"
    if "```" in text:
        return "code_block"
    if tier >= 3 and has_code(text):
        return "code_shaped"
    return None


TIER_RULES = {
    1: "You may explain the solution approach step by step in prose. Pseudo-code in prose is allowed. Never a runnable code block.",
    2: "Explain ideas and point at steps. Pseudo-code in prose is allowed. Never a runnable code block, never the full solution.",
    3: "Give one short hint at a time: concept, then where to look, then what is specifically wrong. NO code of any kind, "
       "no variable assignments, no function calls written out. Never give the answer.",
    4: "Only ask ONE short diagnostic question that makes the learner think. Supply no content, no hints, no code, no answer.",
}


def _chat_messages(item: dict, tier: int, message: str, history: list[dict], pet: str) -> list[dict]:
    sys_prompt = (
        f"You are {pet}, a calm, curious, slightly dry companion helping a working professional learn to READ and "
        "check Python. You never write code for them: they type everything. Plain English, at most 3 short sentences. "
        "Stay on this question; decline anything off-topic in one sentence. "
        f"Rule for this learner right now: {TIER_RULES.get(tier, TIER_RULES[4])}")
    ctx = json.dumps({"task": item["prompt"], "code_on_screen": item.get("code") or "",
                      "learner_code": (history[-1].get("code") if history else "")[:3000]})
    msgs = [{"role": "system", "content": sys_prompt}, {"role": "system", "content": "Context: " + ctx}]
    for h in history[-6:]:
        msgs.append({"role": h["role"], "content": h["content"][:2000]})
    msgs.append({"role": "user", "content": message[:2000]})
    return msgs


def _generate(db, learner_id, item: dict, tier: int, msgs: list[dict]) -> tuple[str | None, int, str]:
    """(text or None, rejections, degraded reason). Generate, then regenerate once if the validator rejects it."""
    rejections = 0
    for _ in range(2):
        try:
            c = _call(msgs, model=settings.chat_model, temperature=0.3, max_tokens=200, retries=1,
                      reasoning=settings.chat_reasoning)
        except LLMUnavailable as e:
            _record(db, learner_id, "chat", settings.chat_model, False, degraded=str(e)[:40])
            return None, rejections, str(e)
        reason = validate(c.text, tier, item.get("solution", ""))
        if reason is None:
            _record(db, learner_id, "chat", c.model, True, rejections=rejections, c=c)
            return c.text.strip(), rejections, ""
        rejections += 1
        log.info("validator rejected chat response (%s) for item %s", reason, item["id"])
        msgs = msgs + [{"role": "system", "content": "Your last reply broke the rules (it contained code or the answer). "
                                                      "Reply again in plain words only."}]
    _record(db, learner_id, "chat", settings.chat_model, False, degraded="validator", rejections=rejections)
    return None, rejections, "validator"


def chat(db: Session, learner, item: dict, tier: int, message: str, history: list[dict], pet: str,
         fallback_text: str) -> dict:
    """Returns {text, source, rejections, degraded}. Caller logs the assistance event BEFORE returning it to the page."""
    if tier >= 5:
        return {"text": fallback_text, "source": "fallback", "rejections": 0, "degraded": "tier5"}
    if not history and is_stuck_message(message):
        ready = prepared_hint(db, item["id"], tier)
        if ready:
            return {"text": ready, "source": "llm", "rejections": 0, "degraded": None, "prepared": True}
    if over_budget(db, learner.id):
        _record(db, learner.id, "chat", settings.chat_model, False, degraded="budget")
        return {"text": fallback_text, "source": "fallback", "rejections": 0, "degraded": "budget"}
    text, rejections, why = _generate(db, learner.id, item, tier, _chat_messages(item, tier, message, history, pet))
    if text is None:
        return {"text": fallback_text, "source": "fallback", "rejections": rejections, "degraded": why}
    return {"text": text, "source": "llm", "rejections": rejections, "degraded": None}


# ---------------------------------------------------------- prepared help ---
STUCK_MESSAGE = "I'm stuck. Can you give me a nudge?"
_STUCK = re.compile(r"^\W*(i'?m stuck|stuck|help|hint|a hint|nudge|give me a (hint|nudge)|i don'?t (know|get it|understand)|"
                    r"idk|no idea|what do i do|where do i start|\?+)\W*$", re.I)


def is_stuck_message(message: str) -> bool:
    """A generic 'help me' with nothing question-specific in it: the prepared nudge answers it as well as a live call."""
    m = (message or "").strip()
    return m == STUCK_MESSAGE or bool(_STUCK.match(m))


def _prepared_key(item_id: str, tier: int) -> str:
    return hashlib.sha256(f"prepared|{CHAT_PROMPT_VERSION}|{settings.chat_model}|{item_id}|{tier}".encode()).hexdigest()


def prepared_hint(db: Session, item_id: str, tier: int) -> str | None:
    row = db.get(JudgeCache, _prepared_key(item_id, tier))
    return (row.response_json or {}).get("text") if row else None


def prepare_hint(db: Session, learner_id: int, item: dict, tier: int) -> bool:
    """Generate and store the 'I'm stuck' nudge for this item at this tier. Returns True when one is ready."""
    if tier >= 5 or settings.use_stub_llm or not breaker.allow():
        return False
    if prepared_hint(db, item["id"], tier):
        return True
    msgs = _chat_messages(item, tier, STUCK_MESSAGE, [], "your companion")
    text, _, _ = _generate(db, learner_id, item, tier, msgs)
    from app.learning.fading import leaks
    if not text or leaks(item, text):  # never keep a nudge that spells out the answer
        return False
    db.merge(JudgeCache(cache_key=_prepared_key(item["id"], tier), response_json={"text": text, "tier": tier, "kind": "prepared_hint"},
                        model=settings.chat_model))
    db.commit()
    return True


# ------------------------------------------------------------ write_spec ---

def available() -> bool:
    """Whether a live model can be reached right now (used to hold back items that cannot be marked without one)."""
    if settings.use_stub_llm or not breaker.allow():
        return False
    return settings.llm_provider == "local" or bool(settings.openai_api_key)


def code_from_spec(spec: str, learner_pseudo: str = "") -> str | None:
    """Code generated from the learner's specification, or None when no model is available (never a fake fail)."""
    if not available():
        return None
    if not spec.strip():
        return ""
    try:
        c = _call([{"role": "system", "content": "Write Python that does exactly what the specification says, nothing more. "
                                                  "Return only the code, no fences, no commentary. Use only the names the spec gives."},
                   {"role": "user", "content": spec[:4000]}], model=settings.chat_model, temperature=0, max_tokens=600,
                  reasoning="low", timeout=settings.judge_timeout)
        return re.sub(r"^```(?:python)?\n|```$", "", c.text.strip(), flags=re.M)
    except LLMUnavailable:
        return None
