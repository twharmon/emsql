"""Compares what JSON functions do with the same in Python."""
import copy, json, random
from decimal import Decimal

from . import Problem, drive

COUNT = 1000
PARTS = ["a", "b", "c", "é", '"', "\\", "\n", "\t", "\x01", "/", "😀", "'", "", "aa", "ab"]
NOTHING = object()


def string(r):
    return "".join(r.choice(PARTS) for _ in range(r.randint(0, 3)))


def value(r, depth=0):
    k = r.random()
    if depth < 3 and k < 0.25:
        return {string(r): value(r, depth + 1) for _ in range(r.randint(0, 4))}
    if depth < 3 and k < 0.5:
        return [value(r, depth + 1) for _ in range(r.randint(0, 4))]
    return r.choice([
        None, True, False, string(r), string(r), r.randint(-5, 5), r.randint(-10 ** 18, 10 ** 18), round(r.uniform(-9, 9), 2),
        r.choice([1.5e30, 1e-9, -0.0, 1e21, 1e22, 123456.789]),
    ])


def write(r, v):
    """Writes a document in one of the many ways that mean the same."""
    space = lambda: r.choice(["", " ", "  "])
    if isinstance(v, dict):
        items = list(v.items())
        r.shuffle(items)
        return "{" + space() + ",".join(space() + write(r, k) + space() + ":" + write(r, x) for k, x in items) + space() + "}"
    if isinstance(v, list):
        return "[" + space() + ("," + space()).join(write(r, x) + space() for x in v) + "]"
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=r.random() < 0.5)
    if isinstance(v, float) and 1e-3 < abs(v) < 1e6 and r.random() < 0.5:
        return format(Decimal(repr(v)), "E") if r.random() < 0.5 else repr(v) + "0"
    return json.dumps(v)


def equal(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, int) and isinstance(b, int):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return float(a) == float(b)
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(equal(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(map(equal, a, b))
    return a == b


def part(doc, step):
    if isinstance(step, str) and isinstance(doc, dict):
        return doc.get(step, NOTHING)
    if isinstance(step, int) and isinstance(doc, list):
        i = step + len(doc) if step < 0 else step
        return doc[i] if 0 <= i < len(doc) else NOTHING
    return NOTHING


def make_path(r, doc):
    path = []
    for _ in range(r.randint(1, 3)):
        if isinstance(doc, dict) and doc and r.random() < 0.8:
            step = r.choice(list(doc))
        elif isinstance(doc, list) and r.random() < 0.8:
            step = r.randint(-len(doc) - 1, len(doc))
        else:
            step = r.choice([string(r), r.randint(-2, 2)])
        path.append(step)
        doc = part(doc, step)
    return path, doc


def quote(s):
    return "'" + s.replace("'", "''") + "'"


def sql_step(step):
    # A statement is one line, so text goes through JSON, which escapes line breaks.
    return str(step) if isinstance(step, int) else f"CAST(JSON {quote(json.dumps([step]))} ->> 0 AS TEXT)"


def case(r):
    """Returns a statement, whether its result is JSON, and the result."""
    doc = value(r)
    literal = "JSON " + quote(write(r, doc))
    kind = r.choice(["normal form", "part", "set", "remove", "equal"])
    if kind == "normal form":
        return f"SELECT CAST({literal} AS TEXT)", True, doc
    if kind == "equal":
        return f"SELECT {literal} = JSON {quote(write(r, doc))}", False, True
    path, found = make_path(r, doc)
    if kind == "part":
        arrow = r.choice(["->", "->>"])
        steps = "".join(f"->({sql_step(s)})" for s in path[:-1]) + f"{arrow}({sql_step(path[-1])})"
        statement = f"SELECT CAST({literal}{steps} AS TEXT)"
        if found is NOTHING or arrow == "->>" and found is None:
            return statement, False, None
        return statement, arrow == "->" or not isinstance(found, str), found

    out = copy.deepcopy(doc)
    parent = out
    for step in path[:-1]:
        parent = part(parent, step)
    last, steps = path[-1], ", ".join(map(sql_step, path))
    is_there = part(parent, last) is not NOTHING
    if kind == "remove":
        if is_there:
            del parent[last]
        return f"SELECT CAST(json_remove({literal}, {steps}) AS TEXT)", True, out
    new = value(r, 2)
    if is_there or isinstance(parent, dict) and isinstance(last, str):
        parent[last] = new
    elif isinstance(parent, list) and last == len(parent):
        parent.append(new)
    return f"SELECT CAST(json_set({literal}, {steps}, JSON {quote(json.dumps(new))}) AS TEXT)", True, out


def run(seed, tools):
    r = random.Random(seed)
    cases = [case(r) for _ in range(COUNT)]
    for (statement, is_json, want), answer in zip(cases, drive(tools, [c[0] for c in cases])):
        got = answer["rows"][0][0] if "rows" in answer else NOTHING
        is_right = got is not NOTHING and (equal(json.loads(got), want) if is_json and got is not None else got == want)
        if not is_right:
            raise Problem(f"{statement}\nwant {want!r}\ngot  {answer}")
    return len(cases)
