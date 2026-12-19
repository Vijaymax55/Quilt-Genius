"""Error-pattern taxonomy (spec §8). One file, so it can be reported and revised in one place.

Each failing submission is classified by its first open check.
"""
CLASSES = {
    "syntax":              "The code could not be read as Python (SyntaxError / IndentationError).",
    "name_error":          "A name was used before it existed (NameError / UnboundLocalError).",
    "type_error":          "An operation got a value of the wrong type (TypeError).",
    "off_by_one":          "Result off by exactly one, a length off by one, or an IndexError.",
    "wrong_branch":        "Ran to completion but produced a different value.",
    "infinite_loop":       "Still running when the time limit was reached.",
    "wrong_output_format": "Right content, wrong shape: type, case, whitespace or formatting differs.",
    "other_exception":     "Any other runtime exception (KeyError, ValueError, ZeroDivisionError, ...).",
}


def _off_by_one(got, exp) -> bool:
    if isinstance(got, bool) or isinstance(exp, bool):
        return False
    if isinstance(got, (int, float)) and isinstance(exp, (int, float)):
        return abs(got - exp) == 1
    if isinstance(got, (list, str)) and isinstance(exp, (list, str)) and type(got) is type(exp):
        return abs(len(got) - len(exp)) == 1
    return False


def _format_only(got, exp) -> bool:
    if got is None or exp is None:
        return False
    if type(got) is not type(exp):
        return str(got).strip().lower() == str(exp).strip().lower() or not isinstance(got, type(exp))
    if isinstance(got, str):
        squash = lambda s: " ".join(s.split()).lower()
        return squash(got) == squash(exp)
    return False


def classify(result: dict) -> str:
    """Classify one failing check from harness output."""
    if result.get("kind") == "syntax":
        return "syntax"
    if result.get("kind") == "timeout":
        return "infinite_loop"
    err = result.get("error") or {}
    etype = err.get("type")
    if etype in ("NameError", "UnboundLocalError"):
        return "name_error"
    if etype == "TypeError":
        return "type_error"
    if etype == "IndexError":
        return "off_by_one"
    if etype:
        return "other_exception"
    got, exp = result.get("got_json"), result.get("expected_json")
    if _off_by_one(got, exp):
        return "off_by_one"
    if _format_only(got, exp):
        return "wrong_output_format"
    return "wrong_branch"


def classify_submission(results: list[dict]) -> str | None:
    for r in results:
        if not r.get("passed"):
            return classify(r)
    return None
