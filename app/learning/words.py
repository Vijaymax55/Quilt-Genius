"""Turn a reference solution into numbered steps in plain English: what to do, never code to copy.

Built from the solution's syntax tree, so it always matches the solution and needs no AI model.
"""
from __future__ import annotations

import ast
import re

OPS = {ast.Add: "plus", ast.Sub: "minus", ast.Mult: "times", ast.Div: "divided by", ast.FloorDiv: "divided (whole number only) by",
       ast.Mod: "remainder after dividing by", ast.Pow: "to the power of", ast.BitOr: "combined with", ast.BitAnd: "that also satisfies"}
CMP = {ast.Eq: "is equal to", ast.NotEq: "is different from", ast.Lt: "is less than", ast.LtE: "is at most", ast.Gt: "is more than",
       ast.GtE: "is at least", ast.In: "is in", ast.NotIn: "is not in", ast.Is: "is", ast.IsNot: "is not"}
CALLS = {"int": "{0} turned into a whole number", "float": "{0} turned into a decimal number", "str": "{0} turned into text",
         "len": "the number of items in {0}", "sum": "the total of {0}", "max": "the largest of {all}", "min": "the smallest of {all}",
         "sorted": "{0} in sorted order", "list": "{0} as a list", "set": "{0} with duplicates removed (a set)", "dict": "{0} as a dictionary",
         "tuple": "{0} as a tuple", "abs": "{0} without its sign", "enumerate": "{0} with a running number for each item",
         "zip": "{all} paired up", "any": "whether any of {0}", "all": "whether all of {0}", "reversed": "{0} in reverse order",
         "type": "the type of {0}", "open": "the file {0}", "next": "the next item of {0}", "bool": "whether {0} counts as true"}
METHODS = {"strip": "{x} with the spaces at both ends removed", "lower": "{x} in lower case", "upper": "{x} in capitals",
           "title": "{x} with each word capitalised", "items": "each key and value in {x}", "keys": "the keys of {x}", "values": "the values of {x}",
           "copy": "a copy of {x}", "read": "everything in {x}", "read_text": "everything in {x}", "readlines": "the lines of {x}",
           "startswith": "whether {x} starts with {0}", "endswith": "whether {x} ends with {0}", "count": "how many times {0} appears in {x}",
           "sum": "the total of {x}", "mean": "the average of {x}", "exists": "whether {x} exists", "json": "the data in {x}",
           "weekday": "the weekday number of {x} (Monday is 0)", "splitlines": "the lines of {x}", "isoformat": "{x} as year-month-day text",
           "isdigit": "whether {x} is all digits", "is_integer": "whether {x} is a whole number", "days": "the days in {x}"}
DO = {"append": "Add {0} to the end of {x}", "extend": "Add every item of {0} to {x}", "remove": "Remove {0} from {x}", "sort": "Sort {x}",
      "add": "Add {0} to {x}", "update": "Update {x} with {0}", "write": "Write {0} to {x}", "write_text": "Write {0} to {x}",
      "insert": "Put {1} into {x} at position {0}", "writeheader": "Write the column names to {x}", "writerow": "Write {0} as a row to {x}",
      "writerows": "Write all of {0} as rows to {x}", "raise_for_status": "Stop with an error if {x} was not successful"}


FUNCS = {"json.load": "the data loaded from {0}", "json.loads": "the data read from {0}", "json.dumps": "{0} written as JSON text",
         "csv.DictReader": "the rows of {0}, each as a dictionary", "csv.reader": "the rows of {0}, each as a list",
         "csv.writer": "a CSV writer for {0}", "csv.DictWriter": "a CSV writer for {0}", "pd.read_csv": "the table read from {0}",
         "date.today": "today's date", "datetime.now": "the date and time now", "os.environ.get": "the environment setting {0}",
         "requests.get": "the reply from {0}", "date.fromisoformat": "{0} turned into a date"}


def _join(parts: list[str], word: str = "and") -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + f" {word} " + parts[-1] if parts else "nothing"


def _name(n: ast.AST) -> str:
    if isinstance(n, ast.Name):
        return n.id
    if isinstance(n, ast.Attribute):
        return f"{_name(n.value)}'s {n.attr}" if isinstance(n.value, (ast.Name, ast.Attribute)) else f"the {n.attr} of {say(n.value)}"
    return say(n)


def _args(c: ast.Call) -> list[str]:
    return [say(a) for a in c.args] + [f"{k.arg} set to {say(k.value)}" for k in c.keywords if k.arg]


def _loops(gens: list) -> str:
    out = ""
    for g in gens:
        out += f" for each {say(g.target)} in {say(g.iter)}"
        if g.ifs:
            out += ", keeping only those where " + _join([_truth(i) for i in g.ifs])
    return out


def _whole(n: ast.AST) -> str:
    """An expression used as one piece of a bigger one."""
    return f"({say(n)})" if isinstance(n, (ast.BinOp, ast.IfExp, ast.BoolOp)) else say(n)


def _truth(n: ast.AST, no: bool = False) -> str:
    """An expression used as a yes/no test."""
    if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
        return _truth(n.operand, not no)
    if isinstance(n, ast.BoolOp) and not no:
        return (" and " if isinstance(n.op, ast.And) else " or ").join(_truth(v) for v in n.values)
    text = say(n)
    if isinstance(n, (ast.Compare, ast.BoolOp)):
        return f"it is not the case that {text}" if no else text
    if text.startswith("whether "):
        return ("it is not the case that " if no else "") + text.removeprefix("whether ")
    return f"{text} is {'false or empty' if no else 'true or not empty'}"


def _call(c: ast.Call) -> str:
    a = _args(c)
    if isinstance(c.func, ast.Name):
        f = c.func.id
        if f == "input":
            return "what the person types" + (f" when asked {a[0]}" if a else "")
        if f == "range":
            if len(a) == 1:
                return f"the whole numbers from 0 up to, but not including, {a[0]}"
            return f"the whole numbers from {a[0]} up to, but not including, {a[1]}" + (f", in steps of {a[2]}" if len(a) > 2 else "")
        if f == "round":
            return f"{a[0]} rounded to " + (f"{a[1]} decimal places" if len(a) > 1 else "a whole number")
        if f == "isinstance":
            return f"whether {a[0]} is of type {a[1]}"
        if f in CALLS and a:
            if f == "enumerate" and len(a) > 1:
                return CALLS[f].format(a[0]) + f", starting at {say((c.args[1:] or [c.keywords[0].value if c.keywords else None])[0])}"
            a = [_whole(x) for x in c.args] + a[len(c.args):]
            more = f", using {_join(a[1:])}" if len(a) > 1 and "{all}" not in CALLS[f] else ""
            return CALLS[f].format(*a, all=_join(a)) + more
        return f"the result of {f}" + (f" given {_join(a)}" if a else "")
    if isinstance(c.func, ast.Attribute):
        x, f = _whole(c.func.value), c.func.attr
        dotted = ast.unparse(c.func)
        if dotted in FUNCS and FUNCS[dotted].count("{0}") <= len(a):
            return FUNCS[dotted].format(*a) + (f", with {_join(a[1:])}" if len(a) > 1 else "")
        if f == "get" and a and len(a) <= 2 and not c.keywords:
            return f"the value for {a[0]} in {x}" + (f", or {a[1]} if it is missing" if len(a) > 1 else "")
        if f == "split":
            return f"{x} split into pieces" + (f" at each {a[0]}" if a else " at the spaces")
        if f == "join" and a:
            return f"{a[0]} joined into one text with {x} between the pieces"
        if f == "replace" and len(a) > 1:
            return f"{x} with every {a[0]} changed to {a[1]}"
        if f in METHODS and METHODS[f].count("{0}") <= len(a):
            return METHODS[f].format(*a, x=x)
        return f"the result of {x}'s {f}" + (f", given {_join(a)}" if a else "")
    return f"the result of {say(c.func)}" + (f" given {_join(a)}" if a else "")


def say(n: ast.AST | None) -> str:
    """An expression as a noun phrase."""
    if n is None:
        return "nothing"
    if isinstance(n, ast.Constant):
        if isinstance(n.value, str):
            v = "(new line)" if n.value == "\n" else n.value.replace("\n", " (new line) ")
            return "an empty text" if v == "" else "a space" if v == " " else f'the text "{v}"'
        return "nothing (None)" if n.value is None else str(n.value)
    if isinstance(n, ast.Name):
        return n.id
    if isinstance(n, ast.Attribute):
        return _name(n)
    if isinstance(n, ast.Call):
        return _call(n)
    if isinstance(n, ast.BinOp):
        same = isinstance(n.left, ast.BinOp) and type(n.left.op) is type(n.op)
        l, r = say(n.left) if same else _whole(n.left), _whole(n.right)
        return f"{l} {OPS.get(type(n.op), 'combined with')} {r}"
    if isinstance(n, ast.UnaryOp):
        if isinstance(n.op, ast.Not):
            return "whether " + _truth(n)
        return f"minus {say(n.operand)}"
    if isinstance(n, ast.BoolOp):
        return "whether " + _truth(n) if any(isinstance(v, (ast.Compare, ast.UnaryOp)) for v in n.values) else " or ".join(say(v) for v in n.values)
    if isinstance(n, ast.Compare):
        out, left = [], n.left
        for op, right in zip(n.ops, n.comparators):
            out.append(f"{say(left)} {CMP[type(op)]} {say(right)}")
            left = right
        return " and ".join(out)
    if isinstance(n, ast.IfExp):
        return f"{say(n.body)} when {_truth(n.test)}, otherwise {say(n.orelse)}"
    if isinstance(n, ast.Subscript):
        x, s = say(n.value), n.slice
        if isinstance(s, ast.Slice):
            if s.lower is not None and s.upper is None and s.step is None and isinstance(s.lower, ast.UnaryOp):
                return f"the last {say(s.lower.operand)} items of {x}"
            a = f"from position {say(s.lower)}" if s.lower else "from the start"
            b = f"up to, but not including, position {say(s.upper)}" if s.upper else "to the end"
            return f"the part of {x} {a} {b}" + (f", in steps of {say(s.step)}" if s.step else "")
        if isinstance(s, ast.Constant) and isinstance(s.value, int):
            return f"the {['first', 'second', 'third'][s.value]} item of {x}" if s.value < 3 else f"the item at position {s.value} of {x}"
        if isinstance(s, ast.UnaryOp) and say(s) == "minus 1":
            return f"the last item of {x}"
        if isinstance(s, (ast.Compare, ast.BoolOp, ast.BinOp)):
            return f"the rows of {x} where {say(s)}"
        if isinstance(s, ast.Constant):
            return f'the "{s.value}" entry of {x}'
        return f"the entry for {say(s)} in {x}"
    if isinstance(n, ast.JoinedStr):
        return "a text made of " + _join([say(v) for v in n.values], "then") if n.values else "an empty text"
    if isinstance(n, ast.FormattedValue):
        spec = "".join(str(v.value) for v in getattr(n.format_spec, "values", []) if isinstance(v, ast.Constant))
        m = re.search(r"\.(\d)f", spec)
        return say(n.value) + (f" shown with {m.group(1)} decimal places" if m else f" formatted as {spec}" if spec else "")
    if isinstance(n, (ast.List, ast.Tuple, ast.Set)):
        if isinstance(n, ast.Tuple):
            return _join([say(e) for e in n.elts])
        kind = "list" if isinstance(n, ast.List) else "set"
        return f"a {kind} holding {_join([say(e) for e in n.elts])}" if n.elts else f"an empty {kind}"
    if isinstance(n, ast.Dict):
        return ("a dictionary with " + _join([f"{say(k)} matched to {say(v)}" for k, v in zip(n.keys, n.values)])) if n.keys else "an empty dictionary"
    if isinstance(n, (ast.ListComp, ast.GeneratorExp, ast.SetComp)):
        kind = {"ListComp": "a list of ", "SetComp": "a set of "}.get(type(n).__name__, "")
        return f"{kind}{say(n.elt)}{_loops(n.generators)}"
    if isinstance(n, ast.DictComp):
        return f"a dictionary matching {say(n.key)} to {say(n.value)}{_loops(n.generators)}"
    if isinstance(n, ast.Lambda):
        return f"a small rule that takes {_join([a.arg for a in n.args.args])} and gives {say(n.body)}"
    if isinstance(n, ast.Starred):
        return f"every item of {say(n.value)}"
    return "the value you need"


def _value(n: ast.AST) -> str:
    text = say(n)
    return "whether " + text if isinstance(n, ast.Compare) else text


def _do(s: ast.stmt) -> tuple[str, list[list]]:
    """One statement as an instruction, plus the blocks nested under it."""
    if isinstance(s, ast.Assign):
        t = s.targets[0]
        where = say(t)
        return f"Set {where} to {_value(s.value)}.", []
    if isinstance(s, ast.AnnAssign):
        return f"Set {say(s.target)} to {say(s.value)}.", []
    if isinstance(s, ast.AugAssign):
        v, x = say(s.value), say(s.target)
        return {ast.Add: f"Add {v} to {x}.", ast.Sub: f"Take {v} away from {x}.", ast.Mult: f"Multiply {x} by {v}.",
                ast.Div: f"Divide {x} by {v}."}.get(type(s.op), f"Change {x} using {v}."), []
    if isinstance(s, ast.FunctionDef):
        a = [x.arg for x in s.args.args]
        d = dict(zip(a[len(a) - len(s.args.defaults):], s.args.defaults))
        names = [n + (f" (normally {say(d[n])})" if n in d else "") for n in a]
        return f"Define a function named {s.name}" + (f" that takes {_join(names)}" if a else " that takes nothing") + ". Inside it:", [s.body]
    if isinstance(s, ast.Return):
        return f"Give back {_value(s.value)}.", []
    if isinstance(s, ast.If):
        return f"Check whether {_truth(s.test)}. If so:", [s.body] + ([s.orelse] if s.orelse else [])
    if isinstance(s, ast.For):
        return f"Go through {say(s.iter)} one at a time, calling each one {say(s.target)}. Each time:", [s.body]
    if isinstance(s, ast.While):
        forever = isinstance(s.test, ast.Constant)
        return ("Keep repeating until something inside stops it. Each time:" if forever else f"Keep repeating as long as {_truth(s.test)}. Each time:"), [s.body]
    if isinstance(s, ast.With):
        i = s.items[0]
        c = i.context_expr
        if isinstance(c, ast.Call) and _name(c.func) == "open":
            mode = next((a.value for a in c.args[1:2] if isinstance(a, ast.Constant)), "r")
            extra = "".join(f", with {k.arg} set to {say(k.value)}" for k in c.keywords)
            verb = {"w": "for writing", "a": "for adding to the end"}.get(str(mode)[0], "for reading")
            return f"Open the file {str(c.args[0].value) if isinstance(c.args[0], ast.Constant) else say(c.args[0])} {verb}{extra}, and call it {say(i.optional_vars)}. While it is open:", [s.body]
        return f"Use {say(c)}" + (f" as {say(i.optional_vars)}" if i.optional_vars else "") + ". During that:", [s.body]
    if isinstance(s, ast.Try):
        return "Attempt this, ready for it to fail:", [s.body] + [h.body for h in s.handlers]
    if isinstance(s, ast.Raise):
        c = s.exc
        if isinstance(c, ast.Call):
            return f"Stop with a {_name(c.func)}" + (f" that says {_join([say(a) for a in c.args])}" if c.args else "") + ".", []
        return "Pass the error on.", []
    if isinstance(s, ast.Assert):
        return f"Assert that {_truth(s.test)}.", []
    if isinstance(s, (ast.Import, ast.ImportFrom)):
        names = _join([a.name + (f" (call it {a.asname})" if a.asname else "") for a in s.names])
        return (f"Bring in {names} from the {s.module} module." if isinstance(s, ast.ImportFrom) else f"Bring in the {names} module."), []
    if isinstance(s, ast.Break):
        return "Leave the loop.", []
    if isinstance(s, ast.Continue):
        return "Skip to the next one.", []
    if isinstance(s, ast.Pass):
        return "Do nothing here.", []
    if isinstance(s, ast.Expr) and isinstance(s.value, ast.Call):
        c = s.value
        if isinstance(c.func, ast.Name) and c.func.id == "print":
            return ("Print " + _join([say(a) for a in c.args], "then") + ".") if c.args else "Print an empty line.", []
        a = _args(c)
        if isinstance(c.func, ast.Attribute) and c.func.attr in DO and all(f"{{{i}}}" not in DO[c.func.attr] for i in range(len(a), 2)):
            return DO[c.func.attr].format(*a, x=say(c.func.value)) + ".", []
        return "Run " + say(c).removeprefix("the result of ") + ".", []
    return "Work out " + say(getattr(s, "value", None)) + ".", []


def _walk(body: list, depth: int, out: list, skip: set) -> None:
    for s in body:
        if isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant):
            continue  # docstrings
        text, blocks = _do(s)
        new = ast.dump(s) not in skip
        mark = len(out)
        out.append((depth, text))
        for i, b in enumerate(blocks):
            if i:
                if isinstance(s, ast.Try):
                    h = s.handlers[i - 1]
                    out.append((depth, f"If it fails{' with ' + _name(h.type) if isinstance(h.type, ast.Name) else ''}"
                                       f"{' (call the error ' + h.name + ')' if h.name else ''}:"))
                else:
                    out.append((depth, "Otherwise:"))
            # lines that are not new but sit in a new place are spelled out too
            _walk(b, depth + 1, out, set() if new and all(ast.dump(x) in skip for x in b) else skip)
        if not new:  # already on the learner's screen
            del out[mark:]


def steps(solution: str, starter: str = "") -> list[str]:
    """Plain-English steps. Statements the starter code already contains are left out."""
    tree = ast.parse(solution)
    try:
        have = {ast.dump(n) for n in ast.walk(ast.parse(starter)) if isinstance(n, ast.stmt)}
    except SyntaxError:
        have = set()
    out: list = []
    _walk(tree.body, 0, out, have)
    if not out:  # only the order changes
        _walk(tree.body, 0, out, set())
    lines, n = [], 0
    for depth, text in out:
        if depth == 0:
            n += 1
        lines.append(f"{n}. {text}" if depth == 0 else "   " * depth + f"• {text}")
    return lines
