"""Compares statements with parameters with SQLite, each run several times with other values.

Many of them have conditions on indexed columns that repeat or are joined by OR. The planner
has special cases for those, some of which depend on whether two parameters are equal.
"""
import os, re, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "sqlite"))
import compare

from . import Problem, Slow

STATEMENTS = 110
# The table that most statements use.
COLUMNS = [("id", "int"), ("p", "bool"), ("v", "int"), ("s", "text"), ("x", "real")]


class Gen(compare.Gen):
    """Writes $1, $2 and so on in place of most literals."""

    def __init__(self, seed):
        super().__init__(seed)
        self.kinds = None  # of the parameters so far, or None for a statement without
        self.compared = set()  # the parameters that are only compared with a column

    def literal(self, kind):
        if self.kinds is None or self.chance(0.3):
            return super().literal(kind)
        same = [i for i, k in enumerate(self.kinds) if k == kind and i not in self.compared]
        if same and self.chance(0.2):
            return f"${self.pick(same) + 1}"
        return self.param(kind)

    def param(self, kind, compared=False):
        if compared:
            self.compared.add(len(self.kinds))
        self.kinds.append(kind)
        return f"${len(self.kinds)}"

    def small(self, kind):
        """Returns one of few values, so that conditions often match."""
        if kind == "int":
            return self.r.randint(0, 40)
        if kind == "real":
            return self.r.randint(-20, 20) / 4
        if kind == "text":
            return self.pick(["a", "b", "ab", "B", "", "é", "zz"])
        return self.chance(0.5)

    def values(self):
        """Returns values for the parameters, of which some are equal and some NULL."""
        pool = {k: [self.small(k), self.small(k)] for k in compare.KINDS}
        out = []
        for i, k in enumerate(self.kinds):
            v = self.pick(pool[k])
            if self.chance(0.06):
                v = None
            elif k == "int" and i in self.compared and self.chance(0.08):
                # An INTEGER can be compared with a REAL, but not be one.
                v += self.pick([0.0, 0.5])
            out.append(v)
        return out

    def condition(self, depth=1):
        column = lambda: self.pick(COLUMNS)
        equal = lambda c, k: f"{c} = {self.param(k, True)}"
        c, k = column()
        n = self.r.random()
        if n < 0.35:
            return equal(c, k)
        if n < 0.5:
            return f"({equal(c, k)} AND {equal(c, k)})"
        if n < 0.6:
            return f"{c} {self.pick(['<', '<=', '>', '>='])} {self.param(k, True)}"
        if n < 0.65:
            return f"{c} IS NULL"
        if n < 0.72:
            return f"{c} IN ({self.param(k, True)}, {self.param(k, True)})"
        if depth == 0:
            return equal(c, k)
        part = lambda: self.condition(0) if self.chance(0.8) else f"({self.condition(0)} AND {self.condition(0)})"
        return "(" + " OR ".join(part() for _ in range(self.r.randint(2, 3))) + ")"

    def focused(self):
        """A statement on f whose conditions its indexes can help with."""
        where = " AND ".join(self.condition() for _ in range(self.r.randint(1, 3)))
        c, k = self.pick(COLUMNS[1:])
        n = self.r.random()
        if n < 0.45:
            return f"SELECT count(*) FROM f WHERE {where}", False
        if n < 0.6:
            return f"SELECT * FROM f WHERE {where}", False
        if n < 0.75:
            return f"SELECT id, {c} FROM f WHERE {where} ORDER BY id{self.pick(['', ' DESC'])} LIMIT {self.r.randint(1, 9)}", True
        if n < 0.85:
            return f"UPDATE f SET {c} = {self.param(k)} WHERE {where} RETURNING id", False
        if n < 0.88:
            return f"DELETE FROM f WHERE id < 40 AND {where} RETURNING id", False
        inner = re.sub(rf"\b({'|'.join(c for c, _ in COLUMNS)})\b", r"b.\1", where)
        return f"SELECT count(*), sum(a.id) FROM f AS a {self.pick(['JOIN', 'LEFT JOIN'])} f AS b ON b.id = a.id AND {inner}", False

    def script(self, count):
        self.tables["f"] = {"cols": list(COLUMNS), "key": ["id"], "self": False}
        columns = ", ".join(f"{c} {compare.KINDS[k]}" for c, k in COLUMNS)
        out = [(f"CREATE TABLE f ({columns}, PRIMARY KEY (id))", False)]
        for _ in range(self.r.randint(1, 4)):
            keys = self.r.sample([c for c, _ in COLUMNS[1:]], self.r.randint(1, 3))
            out.append((f"CREATE INDEX {self.name('i')} ON f ({', '.join(keys)})", False))
        cell = lambda k: "NULL" if self.chance(0.08) else str(self.small(k)).upper() if k == "bool" else repr(self.small(k))
        rows = [f"({i}, {', '.join(cell(k) for _, k in COLUMNS[1:])})" for i in range(self.pick([30, 300, 600]))]
        out.append((f"INSERT INTO f VALUES {', '.join(rows)}", False))
        out += [(self.create_table(), False) for _ in range(2)]
        out += [self.insert() for _ in range(4)]
        while len(out) < count:
            self.kinds, self.compared = [], set()
            n = self.r.random()
            make = self.focused if n < 0.65 else self.query if n < 0.85 else self.ordered_scan if n < 0.93 else self.change
            statement, ordered = make()
            for _ in range(3 if self.kinds else 1):
                out.append((statement, ordered, self.values()))
            self.kinds = None
            if self.chance(0.03):
                out.append(("CHECK", False))
        return out + [("CHECK", False)]


def run(seed, tools):
    stats, problem, statement = compare.run_script(tools.driver, Gen(seed).script(STATEMENTS))
    if problem:
        raise Problem(f"{statement}\n{problem}")
    if stats["slow"]:
        raise Slow()
    return stats["ok"] + stats["errors"]
