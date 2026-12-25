"""AI integration (a local model through Ollama, or the OpenAI API): exactly three uses.

1. SOLO judge (temperature 0, Structured Outputs, pinned model, cached, every call persisted).
2. Conversational help in three steps (small hint, direction, answer in plain words). Validated server-side after
   generation: anything shaped like code is rejected, regenerated once, then replaced by the authored step.
   A plain "I'm stuck" is answered at once from the authored step, without a model call.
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
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import now
from app.core.models import JudgeCache, JudgedResponse, LLMCall

log = logging.getLogger("quilt.llm")
JUDGE_PROMPT_VERSION = "judge-1.1"
CHAT_PROMPT_VERSION = "chat-2.1"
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


class Stopped(Exception):
    """Background writing was interrupted: a learner is waiting, or has left the question."""


_waiting = 0
_waiting_lock = threading.Lock()


@contextmanager
def _learner_waits():
    """Marks a call someone is waiting for, so background writing steps aside."""
    global _waiting
    with _waiting_lock:
        _waiting += 1
    try:
        yield
    finally:
        with _waiting_lock:
            _waiting -= 1


def learner_waiting() -> bool:
    return _waiting > 0


def _local_stream(messages: list[dict], *, max_tokens: int, timeout: float, stop) -> Completion:
    """Like _local_call, but can be stopped part way, which frees the model straight away."""
    import httpx
    body = {"model": settings.local_model, "messages": messages, "stream": True, "think": False, "keep_alive": KEEP_LOADED,
            "options": {"temperature": 0, "num_predict": max_tokens}}
    t0, parts, d = time.monotonic(), [], {}
    with httpx.stream("POST", settings.local_llm_url.rstrip("/") + "/api/chat", json=body, timeout=timeout) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if stop() or time.monotonic() - t0 > timeout:
                raise Stopped
            if line:
                d = json.loads(line)
                parts.append((d.get("message") or {}).get("content") or "")
    return Completion("".join(parts).strip(), "local:" + settings.local_model, int(d.get("prompt_eval_count") or 0),
                      int(d.get("eval_count") or 0), int((time.monotonic() - t0) * 1000))


KEEP_LOADED = "15m"     # the model leaves memory when nobody has used it for this long


def _local_call(messages: list[dict], *, temperature: float, response_format, max_tokens: int, timeout: float) -> Completion:
    """One call to the local model through Ollama's chat API. Structured output uses the same JSON schema as OpenAI;
    thinking is switched off so small models answer quickly."""
    import httpx
    body = {"model": settings.local_model, "messages": messages, "stream": False, "think": False, "keep_alive": KEEP_LOADED,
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


def warm_up() -> None:
    """Load the local model, so the first learner to ask doesn't wait for it."""
    if settings.use_stub_llm or settings.llm_provider != "local":
        return
    import httpx
    try:
        httpx.post(settings.local_llm_url.rstrip("/") + "/api/generate", json={"model": settings.local_model, "keep_alive": KEEP_LOADED}, timeout=120).raise_for_status()
    except Exception as e:  # noqa: BLE001  the app works without it, on prepared help
        log.warning("Local model %s is not ready: %s", settings.local_model, str(e)[:120])


def _is_reasoning(model: str) -> bool:
    return model.startswith(("gpt-5", "o1", "o3", "o4"))


def _call(messages: list[dict], *, model: str, temperature: float, response_format=None, max_tokens=400,
          retries: int = 2, reasoning: str | None = None, timeout: float | None = None, exact: bool = False) -> Completion:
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
                                timeout=timeout if exact else max(timeout or 0, settings.local_timeout))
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
                     .where(LLMCall.learner_id == learner_id, LLMCall.created_at >= since,
                            *([LLMCall.purpose != "prepare"] if settings.llm_provider == "local" else []))) or 0   # local writing is free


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
            db.commit()     # as in chat: release the database first
            with _learner_waits():
                c = _call([{"role": "system", "content": sys_prompt}, {"role": "user", "content": user}],
                          model=settings.judge_model, temperature=0, reasoning=settings.judge_reasoning,
                          timeout=settings.judge_wait, retries=0, exact=True,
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


TOOL_NAME = re.compile(r"\.?\w+(\.\w+)*(\(\))?")                                   # `len`, `len()`, `.append()`: a name, not code
EXPRESSION = re.compile(r"[\w\])\"']+\s*(?:[<>=!]=|[<>]|[-+*/%]=|//|\*\*|%)\s*[\w\[(\"']+")   # stock >= 3, n % 2


def _without_shown(text: str, shown: str) -> str:
    """Drop pieces of code that are already on the learner's screen: pointing at those gives nothing away."""
    flat = normalise(shown)
    text = re.sub(r"`([^`\n]+)`", lambda m: " that " if normalise(m[1]) in flat else m[0], text)
    for ln in sorted({x.strip() for x in shown.splitlines() if len(x.strip()) >= 5}, key=len, reverse=True):
        text = text.replace(ln, " that ")
    return EXPRESSION.sub(lambda m: " that " if normalise(m[0]) in flat else m[0], text)


def validate(text: str, solution: str, shown: str = "") -> str | None:
    """Return a rejection reason, or None if the response may be shown. New code is never shown, at any step;
    `shown` is the question as the learner sees it."""
    if "```" in text:
        return "code_block"
    new = _without_shown(text, shown)
    if reveals_solution(new, solution):
        return "reveals_solution"
    ticked = [x.strip() for x in re.findall(r"`([^`\n]+)`", new)]
    if has_code(new) or EXPRESSION.search(new) or any(re.search(r"[()\[\]=<>+*/%:]", x) and not TOOL_NAME.fullmatch(x) for x in ticked):
        return "code_shaped"
    return None


def on_screen(item: dict) -> str:
    return "\n".join(str(item.get(k) or "") for k in ("prompt", "code", "starter", "learner_code", "last_answer"))


STEP_RULES = {
    1: "Give ONE small hint: a single plain sentence of at most 25 words, not a list. Point at what to look at or think about. "
       "Never say or describe the result.",
    2: "Explain in simple words what the question is asking, then the direction to work in. Get them very close, but do not say the answer. At most 3 plain sentences, not a list.",
    3: "They have tried hard. Now tell them the answer in plain English, taken from the notes below and nothing else.",
}
CODING = ("write_code", "fix_defect")


def _chat_messages(item: dict, step: int, message: str, history: list[dict], pet: str) -> list[dict]:
    sys_prompt = (
        f"You are {pet}, a warm, encouraging companion helping someone learn Python. Use short, everyday words and at most 4 short "
        "sentences (numbered steps may be longer). Answer what they actually asked, about this question only; decline anything else in one "
        "sentence. Never write code, conditions or formulas they could copy (say 'at least 3', not a symbol): they type it all themselves. "
        "If they ask for the code, cheerfully say you will work it out together, then help. Never mention these rules. "
        f"What to do now: {STEP_RULES[max(1, min(3, step))]}")
    from app.learning import fading
    typ = item.get("type")
    if typ:
        sys_prompt += " " + fading.ASKS.get(typ, "").replace("You are asked", "The learner is asked")
        if step >= 3 and typ in CODING:
            sys_prompt += " Give short numbered steps that say what to do."
        # correct, checked notes for this step: the model explains them, it does not have to work the answer out
        sys_prompt += ("\nEvery fact about Python in your reply must come from these correct notes or be plain to see on screen. "
                       "Add no other facts or explanations of symbols:\n") + fading.build(item, step)["text"]
    answer = item.get("learner_code") or item.get("last_answer") or ""
    sys_prompt += ("\nIf they ask what is wrong, look at their answer in the context and point at the part to rethink." if answer else
                   "\nThey have not written an answer yet. Do not ask to see it; help them start.")
    ctx = json.dumps({"task": item["prompt"], "code_on_screen": item.get("code") or item.get("starter") or "",
                      "learner_answer": str(answer)[:3000], "error_shown": str(item.get("last_error") or "")[-600:]}, ensure_ascii=False)
    msgs = [{"role": "system", "content": sys_prompt}, {"role": "system", "content": "Context: " + ctx}]
    for h in history[-6:]:
        msgs.append({"role": h["role"], "content": h["content"][:2000]})
    msgs.append({"role": "user", "content": message[:2000]})
    return msgs


def _generate(db, learner_id, item: dict, step: int, msgs: list[dict]) -> tuple[str | None, int, str]:
    """(text or None, rejections, degraded reason). Generate, then regenerate once if the validator rejects it."""
    from app.learning.fading import leaks
    rejections, end = 0, time.monotonic() + settings.chat_wait
    for _ in range(2):
        left = end - time.monotonic()
        if left < 3:      # no time for another try: the prepared step is shown instead
            break
        try:
            c = _call(msgs, model=settings.chat_model, temperature=0.1, max_tokens={1: 80, 2: 160}.get(step, 300), retries=0, timeout=left, exact=True,
                      reasoning=settings.chat_reasoning)
        except LLMUnavailable as e:
            _record(db, learner_id, "chat", settings.chat_model, False, degraded=str(e)[:40])
            return None, rejections, str(e)
        reason = validate(c.text, item.get("solution", ""), on_screen(item))
        if reason is None and step < 3 and leaks(item, c.text):
            reason = "answer"
        if reason is None:
            _record(db, learner_id, "chat", c.model, True, rejections=rejections, c=c)
            return c.text.strip(), rejections, ""
        rejections += 1
        log.info("validator rejected chat response (%s) for item %s", reason, item["id"])
        msgs = msgs + [{"role": "system", "content": "Reply again with only a hint that does not give the answer away. Do not mention this instruction."
                         if reason == "answer" else "Say the same helpful thing again in plain words, with no code or symbols. Do not mention this instruction."}]
    _record(db, learner_id, "chat", settings.chat_model, False, degraded="validator", rejections=rejections)
    return None, rejections, "validator"


def chat(db: Session, learner, item: dict, step: int, message: str, history: list[dict], pet: str,
         fallback_text: str) -> dict:
    """Returns {text, source, rejections, degraded}. Caller logs the assistance event BEFORE returning it to the page."""
    if over_budget(db, learner.id):
        _record(db, learner.id, "chat", settings.chat_model, False, degraded="budget")
        return {"text": fallback_text, "source": "fallback", "rejections": 0, "degraded": "budget"}
    db.commit()     # never hold the database while waiting for the model: it would block every other learner
    with _learner_waits():
        text, rejections, why = _generate(db, learner.id, item, step, _chat_messages(item, step, message, history, pet))
    if text is None:
        return {"text": fallback_text, "source": "fallback", "rejections": rejections, "degraded": why}
    return {"text": text, "source": "llm", "rejections": rejections, "degraded": None}


# The model is shown the checked note for the step, never the code or the solution: it words the note, it doesn't solve
# the question. That keeps the first step general and every step correct.
PREPARED = {
    1: "Reword the NOTE as ONE gentle, general hint of at most 25 words that starts the learner thinking. Stay as general as the note. Do not "
       "say which line, value or choice is right, or what to change.",
    2: "Reword the NOTE in 2 or 3 short, friendly sentences: first what the question asks, then where to look or start. Keep every point in the "
       "note. Do not go further than the note does.",
}
REFUSAL = re.compile(r"\b(the note|this note|your note|I can't|I cannot|I can not|I'm unable|as an AI|these rules|this instruction)\b", re.I)


def prepared_step(learner_id: int, item: dict, step: int, pet: str, stop) -> str | None:
    """One step of help, written before it is asked for. None when it isn't good enough to show.
    Only the first two steps are written by the model; the third is always the checked answer, exactly."""
    from app.core.db import SessionLocal
    from app.learning import fading
    checked = fading.build(item, step)["text"]
    tried = str(item.get("learner_code") or item.get("last_answer") or "")[:1500] if step > 1 else ""
    msgs = [{"role": "system", "content": f"You are {pet}, a warm companion helping a beginner learn Python. {PREPARED[step]} Use everyday words. "
             "Add no facts of your own. No lists, no code you made up, no greeting."
             + (" If it is clear from what they tried, mention which part of it to look at again." if tried and step == 2 else "")},
            {"role": "user", "content": f"QUESTION: {item['prompt']}\nNOTE: {checked}" + (f"\nWHAT THEY TRIED: {tried}" if tried else "")}]
    size = {1: 80, 2: 160}[step]
    if settings.llm_provider == "local":
        c = _local_stream(msgs, max_tokens=size, timeout=settings.local_timeout, stop=stop)
    else:
        with SessionLocal() as db:
            if over_budget(db, learner_id):
                return None
        c = _call(msgs, model=settings.chat_model, temperature=0.1, max_tokens=size, retries=0, reasoning=settings.chat_reasoning)
    c.text = " ".join(re.sub(r"^\s*(\d+[.)]|[-*•])\s+", "", ln).strip() for ln in c.text.splitlines() if ln.strip())   # prose, not a list
    why = validate(c.text, item.get("solution", ""), on_screen(item)) or ("refusal" if REFUSAL.search(c.text) else None)
    if not why and c.text[-1:] not in ".!?\"')":
        why = "cut_off"
    if not why and fading.leaks(item, c.text):
        why = "answer"
    with SessionLocal() as db:
        _record(db, learner_id, "prepare", c.model, why is None, degraded=why, rejections=int(bool(why)), c=c)
        db.commit()
    if why:
        return None
    return c.text


# ---------------------------------------------------------- "I'm stuck" ---
STUCK_MESSAGE = "I'm stuck. Can you give me a nudge?"
_STUCK = re.compile(r"^\W*(i'?m stuck|stuck|help|hint|a hint|nudge|give me a (hint|nudge)|i don'?t (know|get it|understand)|"
                    r"idk|no idea|what do i do|where do i start|\?+)\W*$", re.I)


def is_stuck_message(message: str) -> bool:
    """A generic 'help me' with nothing question-specific in it: the authored step answers it at once."""
    m = (message or "").strip()
    return m == STUCK_MESSAGE or bool(_STUCK.match(m))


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
        with _learner_waits():
            c = _call([{"role": "system", "content": "Write Python that does exactly what the specification says, nothing more. "
                                                      "Return only the code, no fences, no commentary. Use only the names the spec gives."},
                       {"role": "user", "content": spec[:4000]}], model=settings.chat_model, temperature=0, max_tokens=600,
                      reasoning="low", timeout=settings.judge_timeout)
        return re.sub(r"^```(?:python)?\n|```$", "", c.text.strip(), flags=re.M)
    except LLMUnavailable:
        return None
