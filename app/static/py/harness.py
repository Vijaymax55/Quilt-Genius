"""Quilt test harness. The SAME file runs in two places:

  * in the browser, inside Pyodide in a Web Worker (fast, non-authoritative feedback);
  * on the server, in a sandboxed subprocess (authoritative: only this result moves u and s).

Pure standard library; must stay compatible with Pyodide's CPython.

A test is a dict:
  name         short id
  description  plain-language statement of what the check expects
  inputs       what the person "types", in order, when the code calls input() (optional)
  setup        code run before the learner's code (defines inputs, writes files)
  check        expression evaluated after the learner's code; `__stdout__` holds printed output
  expect       the expected value (JSON)
"""
import io
import json
import sys
import traceback
from contextlib import redirect_stdout

LEARNER_FILE = "<your code>"
MAX_OUT = 10_000


class _Timeout(BaseException):
    """BaseException so learner code's `except Exception:` cannot swallow it."""


def _norm(v):
    if isinstance(v, tuple):
        return [_norm(x) for x in v]
    if isinstance(v, list):
        return [_norm(x) for x in v]
    if isinstance(v, dict):
        return {str(k) if not isinstance(k, str) else k: _norm(x) for k, x in v.items()}
    if isinstance(v, set):
        try:
            return sorted(_norm(x) for x in v)
        except TypeError:
            return [_norm(x) for x in v]
    return v


def _equal(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= 1e-6 * max(1.0, abs(b))
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_equal(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def _jsonable(v):
    try:
        json.dumps(v)
        return v
    except (TypeError, ValueError):
        return None


def _learner_line(tb):
    line = None
    for fr in traceback.extract_tb(tb):
        if fr.filename == LEARNER_FILE:
            line = fr.lineno
    return line


def _no_input(*_a, **_k):
    raise RuntimeError("input() is not used in these problems: the data is already defined for you")


def _typed(lines):
    """input() for tests that say what the person types. The question is not added to the printed output."""
    waiting = list(lines)

    def _input(prompt=""):
        if not waiting:
            raise RuntimeError("your code asked for more input than was typed")
        return str(waiting.pop(0))
    return _input


def _arm_timer(seconds):
    if not seconds:
        return False
    try:
        import signal

        def _handler(signum, frame):
            raise _Timeout()

        signal.signal(signal.SIGALRM, _handler)
        signal.setitimer(signal.ITIMER_REAL, seconds)
        return True
    except Exception:
        return False


def _disarm_timer():
    try:
        import signal
        signal.setitimer(signal.ITIMER_REAL, 0)
    except Exception:
        pass


def run_tests(code, tests, per_test_timeout=None):
    try:
        compiled = compile(code, LEARNER_FILE, "exec")
    except SyntaxError as e:
        err = {"type": type(e).__name__, "message": e.msg or str(e), "line": e.lineno,
               "traceback": "".join(traceback.format_exception_only(type(e), e))}
        return [{"name": t["name"], "description": t.get("description", ""), "passed": False,
                 "kind": "syntax", "expected": repr(t.get("expect")), "got": None,
                 "expected_json": _jsonable(t.get("expect")), "got_json": None, "error": err}
                for t in tests]

    results = []
    for t in tests:
        ns = {"__name__": "__main__", "input": _typed(t["inputs"]) if t.get("inputs") else _no_input}
        out = io.StringIO()
        res = {"name": t["name"], "description": t.get("description", ""), "passed": False,
               "kind": "value", "expected": repr(t.get("expect")), "got": None,
               "expected_json": _jsonable(t.get("expect")), "got_json": None, "error": None}
        armed = _arm_timer(per_test_timeout)
        try:
            exec(t.get("setup") or "", ns)
            with redirect_stdout(out):
                exec(compiled, ns)
            ns["__stdout__"] = out.getvalue()[:MAX_OUT]
            got = _norm(eval(t["check"], ns))
            expect = _norm(t.get("expect"))
            res["got"] = repr(got)[:2000]
            res["got_json"] = _jsonable(got)
            res["passed"] = _equal(got, expect)
        except _Timeout:
            res["kind"] = "timeout"
            res["error"] = {"type": "Timeout", "message": "the code was still running when time ran out",
                            "line": None, "traceback": ""}
        except BaseException as e:  # learner code may raise anything, including SystemExit
            res["kind"] = "exception"
            res["error"] = {"type": type(e).__name__, "message": str(e)[:500],
                            "line": _learner_line(e.__traceback__),
                            "traceback": "".join(traceback.format_exception(type(e), e, e.__traceback__))[-3000:]}
        finally:
            if armed:
                _disarm_timer()
        res["stdout"] = out.getvalue()[:MAX_OUT]
        results.append(res)
    return results


def run_json(payload_json):
    """Entry point used by the Pyodide worker: JSON in, JSON out."""
    p = json.loads(payload_json)
    return json.dumps(run_tests(p["code"], p["tests"], p.get("timeout")))


def _sandbox():
    """Server-side only: cap resources and cut the network before learner code runs."""
    try:
        import resource
        mem = int(sys.argv[1]) * 1024 * 1024 if len(sys.argv) > 1 else 256 * 1024 * 1024
        for lim, val in ((getattr(resource, "RLIMIT_AS", None), mem),
                         (resource.RLIMIT_FSIZE, 1024 * 1024),
                         (resource.RLIMIT_NOFILE, 64),
                         (getattr(resource, "RLIMIT_NPROC", None), 0)):
            if lim is None:
                continue
            try:
                resource.setrlimit(lim, (val, val))
            except (ValueError, OSError):
                pass  # not every platform honours every limit (e.g. RLIMIT_AS on macOS)
    except ImportError:
        pass
    for mod in ("socket", "_socket", "ssl", "_ssl", "subprocess", "multiprocessing", "ctypes", "_ctypes"):
        sys.modules[mod] = None  # import now raises ImportError


if __name__ == "__main__" and sys.platform != "emscripten":  # not when loaded into Pyodide
    payload = json.loads(sys.stdin.read())
    _sandbox()
    sys.stdout.write(json.dumps(run_tests(payload["code"], payload["tests"], payload.get("timeout"))))
