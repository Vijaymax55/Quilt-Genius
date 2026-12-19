"""One provider wrapper, one method: `generate(level, problem, code, ...) -> str`.

Used for exactly two things:
  level 3       the live locational hint (ladder arms), filtered by hints.guardrail
  level "chat"  the free-form chat (Arm A), unfiltered by design

No participant identifier is ever sent to the provider. Every prompt and
response is logged locally (var/llm.jsonl) against the participant CODE only.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .config import ROOT, settings


class ProviderError(Exception):
    pass


L3_SYSTEM = """You give a LOCATIONAL hint to an adult learning Python.
Say which line number (or small region) of the learner's code is responsible for the first open check,
and name the category of the problem (for example: a name used before it exists, a loop that stops one
item early, a comparison that points the wrong way, a value of the wrong type, output in the wrong shape).
Rules you must never break:
- Do not write any code, not even a single line or expression.
- Do not state the corrected code or the exact fix.
- One or two plain sentences, calm and encouraging.
- Never use the words wrong, failed, error or incorrect; say "doesn't match yet" or "still open"."""

CHAT_SYSTEM = """You are a helpful Python assistant for an adult learner who is working on the exercise below.
Stay on Python and on this exercise; if asked about anything else, kindly steer back to the exercise.
You may explain ideas and you may write code.

Exercise:
{prompt}"""


def _numbered(code: str) -> str:
    return "\n".join(f"{i:>3} | {ln}" for i, ln in enumerate(code.splitlines(), 1))


def _l3_user(problem: dict, code: str, failing: dict | None) -> str:
    parts = [f"Exercise:\n{problem['prompt']}", f"Learner's code (with line numbers):\n{_numbered(code)}"]
    if failing:
        err = failing.get("error") or {}
        parts.append("First open check: " + (failing.get("description") or failing.get("name", "")) +
                     f"\nExpected: {failing.get('expected')}\nGot: {failing.get('got')}" +
                     (f"\nException: {err.get('type')}: {err.get('message')} (line {err.get('line')})" if err else ""))
    return "\n\n".join(parts)


class Provider:
    name = "base"

    def generate(self, level, problem: dict, code: str, *, failing: dict | None = None,
                 history: list[dict] | None = None, message: str | None = None) -> tuple[str, int]:
        """Returns (text, token_count). Raises ProviderError on any failure."""
        raise NotImplementedError


class AnthropicProvider(Provider):
    name = "anthropic"

    def __init__(self):
        import anthropic
        self._anthropic = anthropic
        # Credentials resolve from the environment (ANTHROPIC_API_KEY or an `ant auth login` profile).
        self.client = anthropic.Anthropic(timeout=settings.llm_timeout, max_retries=0)

    def generate(self, level, problem, code, *, failing=None, history=None, message=None):
        if level == "chat":
            model, system, max_tokens = settings.chat_model, CHAT_SYSTEM.format(prompt=problem["prompt"]), 4000
            msgs = [{"role": t["role"], "content": t["content"]} for t in (history or [])]
            msgs.append({"role": "user", "content": f"My current code:\n```python\n{code}\n```\n\n{message}"})
        else:
            model, system, max_tokens = settings.l3_model, L3_SYSTEM, 1000
            msgs = [{"role": "user", "content": _l3_user(problem, code, failing)}]
        a = self._anthropic
        try:
            resp = self.client.beta.messages.create(
                model=model, max_tokens=max_tokens, system=system, messages=msgs,
                output_config={"effort": "low"},
                betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            )
        except (a.APITimeoutError, a.APIConnectionError, a.RateLimitError, a.APIStatusError) as e:
            raise ProviderError(f"{type(e).__name__}: {e}") from e
        if resp.stop_reason == "refusal":
            raise ProviderError("refusal")
        text = "".join(b.text for b in resp.content if b.type == "text").strip()
        if not text:
            raise ProviderError("empty response")
        return text, (resp.usage.output_tokens or 0)


class StubProvider(Provider):
    """Deterministic, offline. Used in tests and when no API key is configured."""
    name = "stub"

    def generate(self, level, problem, code, *, failing=None, history=None, message=None):
        if level == "chat":
            return ("Here is one way to think about it: break the task into small steps, "
                    "print intermediate values, and check each step against the example. "
                    "(Offline assistant: set QUILT_LLM_PROVIDER=anthropic for live replies.)"), 0
        if failing:
            err = failing.get("error") or {}
            if err.get("line"):
                return (f"Look at line {err['line']}: the check \"{failing.get('description') or failing['name']}\" "
                        f"stops there with a {err.get('type')}. Read that line slowly and ask what each name holds at that moment."), 0
            return ("Your code runs all the way through, so the place to look is the line that builds the final "
                    f"value. For \"{failing.get('description') or failing['name']}\" the result doesn't match yet: "
                    "this is a logic question, not a typing one."), 0
        return "Every check is passing with this code. Try submitting it.", 0


_provider: Provider | None = None


def get_provider() -> Provider:
    global _provider
    if _provider is None:
        _provider = AnthropicProvider() if settings.llm_provider == "anthropic" else StubProvider()
    return _provider


def set_provider(p: Provider | None) -> None:
    """Inject a provider (tests)."""
    global _provider
    _provider = p


def log_call(participant_code: str, level, problem_id: str, request: str, response: str | None,
             ok: bool, ms: float) -> None:
    path = ROOT / "var" / "llm.jsonl"
    path.parent.mkdir(exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps({"t": time.time(), "participant": participant_code, "level": level,
                            "problem": problem_id, "provider": get_provider().name,
                            "request": request, "response": response, "ok": ok, "ms": round(ms)}) + "\n")
