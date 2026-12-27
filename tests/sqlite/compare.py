#!/usr/bin/env python3
"""Runs random SQL on emsql and on SQLite and compares the results.

    baf build tests/sqlite/driver -o driver
    tests/sqlite/compare.py ./driver [first seed] [seeds] [statements]
"""
import json, os, random, re, sqlite3, subprocess, sys
from concurrent.futures import ProcessPoolExecutor
from itertools import repeat

KINDS = {"int": "INTEGER", "real": "REAL", "text": "TEXT", "bool": "BOOLEAN"}
WORDS = ["a", "b", "ab", "abc", "B", "", "é", "zz", "a_b", "x%y", "it's", "long" * 30]


class Gen:
    def __init__(self, seed):
        self.r = random.Random(seed)
        self.tables = {}
        self.indexes = []
        self.names = 0
        self.plain = False  # leaves out subqueries

    def pick(self, xs):
        return self.r.choice(xs)

    def chance(self, p):
        return self.r.random() < p

    def name(self, prefix):
        self.names += 1
        return prefix + str(self.names)

    def literal(self, kind):
        r = self.r
        if kind == "int":
            return str(r.randint(-5, 30))
        if kind == "real":
            return repr(r.randint(-40, 40) / 4)
        if kind == "text":
            return "'" + self.pick(WORDS).replace("'", "''") + "'"
        return self.pick(["TRUE", "FALSE"])

    def value(self, kind, null=0.15):
        return "NULL" if self.chance(null) else self.literal(kind)

    # ---- Schema ----

    def create_table(self):
        name = self.name("t")
        cols = [("id", "int")] if self.chance(0.7) else [("k1", self.pick(["int", "text"])), ("k2", self.pick(["int", "text"]))]
        key = [c for c, _ in cols]
        parts = []
        for i in range(self.r.randint(2, 5)):
            cols.append((f"c{i}", self.pick(["int", "int", "real", "text", "text", "bool"])))
        for c, k in cols:
            p = f"{c} {KINDS[k]}"
            if c in key:
                p += " NOT NULL"
            elif self.chance(0.15):
                p += " NOT NULL DEFAULT " + self.literal(k)
            elif self.chance(0.2):
                p += " DEFAULT " + self.literal(k)
            parts.append(p)
        parts.append(f"PRIMARY KEY ({', '.join(key)})")
        self_fk = False
        for c, k in cols:
            if c in key:
                continue
            if self.chance(0.12):
                parts.append(f"UNIQUE ({c})")
            if k == "int" and self.chance(0.4):
                parents = [n for n, t in self.tables.items() if t["key"] == ["id"]]
                if self.chance(0.2) and key == ["id"]:
                    parents = [name]
                if parents:
                    a = lambda: self.pick(["NO ACTION", "CASCADE", "SET NULL", "RESTRICT"])
                    parent = self.pick(parents)
                    self_fk = self_fk or parent == name
                    parts.append(f"FOREIGN KEY ({c}) REFERENCES {parent}(id) ON DELETE {a()} ON UPDATE {a()}")
            if self.chance(0.08):
                parts.append(f"CHECK ({c} <> {self.literal(k)})")
        self.tables[name] = {"cols": cols, "key": key, "self": self_fk}
        return f"CREATE TABLE {name} ({', '.join(parts)})"

    def create_index(self):
        t = self.pick(list(self.tables))
        cols = [c for c, _ in self.tables[t]["cols"]]
        n = self.r.randint(1, min(3, len(cols)))
        name = self.name("i")
        unique = "UNIQUE " if self.chance(0.1) else ""
        where = ""
        if self.chance(0.25):
            where = " WHERE " + self.predicate([(t, c, k) for c, k in self.tables[t]["cols"]], 1, simple=True)
            where = where.replace(t + ".", "")
        self.indexes.append(name)
        return f"CREATE {unique}INDEX {name} ON {t} ({', '.join(self.r.sample(cols, n))}){where}"

    # ---- Expressions ----

    def columns(self, scope, kind):
        return [f"{t}.{c}" for t, c, k in scope if k == kind]

    def expr(self, scope, kind, depth):
        r = self.r
        cols = self.columns(scope, kind)
        if depth <= 0 or self.chance(0.35):
            if cols and self.chance(0.8):
                return self.pick(cols)
            return self.value(kind, 0.05) if kind != "bool" else self.literal(kind)
        d = depth - 1
        e = lambda k: self.expr(scope, k, d)
        if kind == "bool":
            return "(" + self.predicate(scope, depth) + ")"
        common = [
            lambda: f"CASE WHEN {self.predicate(scope, d)} THEN {e(kind)} ELSE {e(kind)} END",
            lambda: f"CASE {e('int')} WHEN {self.literal('int')} THEN {e(kind)} WHEN {self.literal('int')} THEN {e(kind)} END",
            lambda: f"coalesce({e(kind)}, {e(kind)})",
            lambda: f"nullif({e(kind)}, {e(kind)})",
        ]
        own = {
            "int": [
                lambda: f"({e('int')} {self.pick('+-')} {e('int')})",
                lambda: f"({e('int')} * {self.literal('int')})",
                lambda: f"({e('int')} / {r.randint(1, 7)})",
                lambda: f"({e('int')} % {r.randint(1, 7)})",
                lambda: f"length({e('text')})",
                lambda: f"abs({e('int')})",
                lambda: f"(-{e('int')})",
                lambda: f"instr({e('text')}, {e('text')})",
            ],
            "real": [
                lambda: f"({e('real')} {self.pick('+-')} {e('real')})",
                lambda: f"({e('real')} * {self.pick(['0.5', '2.0', '-1.0'])})",
                lambda: f"({e('real')} + {self.literal('int')})",
                lambda: f"CAST({e('int')} AS REAL)",
            ],
            "text": [
                lambda: f"({e('text')} || {self.literal('text')})",
                lambda: f"upper(CAST({e('int')} AS TEXT))",
                lambda: f"substr({e('text')}, {r.randint(1, 3)}, {r.randint(0, 4)})",
                lambda: f"replace({e('text')}, 'a', 'q')",
                lambda: f"trim({e('text')})",
            ],
        }[kind]
        return self.pick(common + own * 2)()

    def predicate(self, scope, depth, simple=False):
        kind = self.pick(["int", "int", "real", "text", "text", "bool"])
        cols = [c for k in ["int", "real", "text", "bool"] for c in self.columns(scope, k)]
        d = depth - 1
        e = (lambda k: self.pick(self.columns(scope, k)) if self.columns(scope, k) else self.literal(k)) if simple else (lambda k: self.expr(scope, k, d))
        op = self.pick(["=", "=", "<", "<=", ">", ">=", "<>"])
        options = [
            lambda: f"{e(kind)} {op} {self.literal(kind)}",
            lambda: f"{e(kind)} {op} {self.literal(kind)}",
            lambda: f"{self.pick(cols)} IS {self.pick(['', 'NOT '])}NULL",
        ]
        if not simple:
            options += [
                lambda: f"{e(kind)} {op} {e(kind)}",
                lambda: f"{e('int')} {op} {e('real')}",
                lambda: f"{e(kind)} IS {self.pick(['', 'NOT '])}DISTINCT FROM {e(kind)}",
                lambda: f"{e(kind)} {self.pick(['', 'NOT '])}IN ({', '.join(self.value(kind, 0.07) for _ in range(self.r.randint(1, 4)))})",
                lambda: f"{e(kind)} {self.pick(['', 'NOT '])}BETWEEN {self.literal(kind)} AND {self.literal(kind)}",
                lambda: f"{e('text')} {self.pick(['', 'NOT '])}LIKE {self.pick(['%a%', 'a%', '_b%', '', '%', 'a_b', 'it%'])!r}",
            ]
            if depth > 0:
                p = lambda: self.predicate(scope, d)
                options += [
                    lambda: f"({p()} AND {p()})",
                    lambda: f"({p()} OR {p()})",
                    lambda: f"({p()} OR {p()})",
                    lambda: f"NOT ({p()})",
                ]
                if self.tables and not self.plain:
                    options += [
                        lambda: f"{self.pick(['', 'NOT '])}EXISTS ({self.subquery(scope, None)})",
                        lambda: f"{e(kind)} {self.pick(['', 'NOT '])}IN ({self.subquery(scope, kind)})",
                        lambda: f"{e('int')} {op} (SELECT {self.pick(['count(*)', 'max(s.v)', 'min(s.v)'])} FROM ({self.subquery(None, 'int', 'v')}) s)",
                    ]
        return self.pick(options)()

    def subquery(self, outer, kind, alias=None):
        t = self.pick(list(self.tables))
        a = self.name("s")
        own = [(a, c, k) for c, k in self.tables[t]["cols"]]
        if kind is None:
            what = "1"
        else:
            fit = self.columns(own, kind)
            what = self.pick(fit) if fit else self.literal(kind)
        if alias:
            what += " AS " + alias
        scope = own + (outer or [])
        return f"SELECT {what} FROM {t} AS {a} WHERE {self.predicate(scope, 0 if outer else 1)}"

    # ---- Queries ----

    def source(self, ctes):
        """Returns the text of a FROM item and its columns."""
        a = self.name("x")
        if ctes and self.chance(0.5):
            n, cols = self.pick(ctes)
            return f"{n} AS {a}", [(a, c, k) for c, k in cols]
        if self.chance(0.12):
            text, kinds = self.core([], named=True)
            return f"({text}) AS {a}", [(a, f"o{i}", k) for i, k in enumerate(kinds)]
        t = self.pick(list(self.tables))
        return f"{t} AS {a}", [(a, c, k) for c, k in self.tables[t]["cols"]]

    def core(self, ctes, named=False, kinds=None):
        text, scope = self.source(ctes)
        for _ in range(self.pick([0, 0, 0, 1, 1, 2])):
            s, cols = self.source(ctes)
            both = scope + cols
            on = self.predicate(both, 1)
            for k in ["int", "text"]:
                l, m = self.columns(scope, k), self.columns(cols, k)
                if l and m and self.chance(0.8):
                    on = f"{self.pick(l)} = {self.pick(m)}" + (f" AND {self.predicate(both, 1)}" if self.chance(0.3) else "")
                    break
            text += f" {self.pick(['JOIN', 'LEFT JOIN'])} {s} ON {on}"
            scope = both
        where = f" WHERE {self.predicate(scope, 2)}" if self.chance(0.7) else ""
        want = kinds or [self.pick(list(KINDS)) for _ in range(self.r.randint(1, 4))]
        tail = ""
        distinct = ""
        if self.chance(0.25):
            keys = []
            for _ in range(self.r.randint(0, 2)):
                t, c, k = self.pick(scope)
                keys.append((f"{t}.{c}", k))
            items = []
            for k in want:
                fit = [c for c, kk in keys if kk == k]
                if fit and self.chance(0.6):
                    items.append(self.pick(fit))
                else:
                    items.append(self.aggregate(scope, k))
            if keys:
                tail = " GROUP BY " + ", ".join(c for c, _ in keys)
            if self.chance(0.3):
                tail += f" HAVING {self.aggregate(scope, 'int')} {self.pick(['>', '<=', '<>'])} {self.literal('int')}" if keys else ""
        else:
            items = [self.expr(scope, k, 2) for k in want]
            if self.chance(0.2):
                distinct = "DISTINCT "
        if named:
            items = [f"{e} AS o{i}" for i, e in enumerate(items)]
        return f"SELECT {distinct}{', '.join(items)} FROM {text}{where}{tail}", want

    def aggregate(self, scope, kind):
        e = lambda k: self.expr(scope, k, 1)
        d = "DISTINCT " if self.chance(0.2) else ""
        if kind == "int":
            return self.pick([lambda: "count(*)", lambda: f"count({d}{e(self.pick(['int', 'text', 'real']))})", lambda: f"sum({d}{e('int')})", lambda: f"min({e('int')})", lambda: f"max({e('int')})"])()
        if kind == "real":
            return self.pick([lambda: f"avg({d}{e('int')})", lambda: f"sum({d}{e('real')})", lambda: f"max({e('real')})", lambda: f"avg({e('real')})"])()
        if kind == "text":
            return f"{self.pick(['min', 'max'])}({e('text')})"
        return f"(count({d}{e('int')}) > {self.r.randint(0, 5)})"

    def query(self):
        head = ""
        ctes = []
        if self.chance(0.15):
            for _ in range(self.r.randint(1, 2)):
                text, kinds = self.core(ctes, named=True)
                n = self.name("w")
                head += (", " if head else "WITH ") + f"{n} AS ({text})"
                ctes.append((n, [(f"o{i}", k) for i, k in enumerate(kinds)]))
            head += " "
        text, kinds = self.core(ctes)
        for _ in range(self.pick([0, 0, 0, 0, 1, 2])):
            more, _ = self.core(ctes, kinds=kinds)
            text += f" {self.pick(['UNION', 'UNION ALL'])} {more}"
        ordered = self.chance(0.6)
        if ordered:
            keys = list(range(1, len(kinds) + 1))
            self.r.shuffle(keys)
            text += " ORDER BY " + ", ".join(f"{k}{self.pick(['', ' ASC', ' DESC'])}{self.pick(['', '', ' NULLS FIRST', ' NULLS LAST'])}" for k in keys)
            if self.chance(0.5):
                text += f" LIMIT {self.r.randint(0, 12)}"
                if self.chance(0.4):
                    text += f" OFFSET {self.r.randint(0, 5)}"
        return head + text, ordered

    def ordered_scan(self):
        """A plain query whose order an index may give."""
        t = self.pick(list(self.tables))
        cols = self.tables[t]["cols"]
        scope = [(t, c, k) for c, k in cols]
        keys = self.r.sample([c for c, _ in cols], self.r.randint(1, min(3, len(cols))))
        keys += [c for c, _ in cols if c not in keys]
        way = self.pick(["", " DESC"])
        text = f"SELECT {', '.join(c for c, _ in cols)} FROM {t}"
        if self.chance(0.6):
            text += " WHERE " + " AND ".join(self.predicate(scope, 0, simple=True) for _ in range(self.r.randint(1, 3)))
        nulls = lambda: self.pick(["", "", "", " NULLS FIRST", " NULLS LAST"])
        text += " ORDER BY " + ", ".join(c + way + nulls() for c in keys)
        if self.chance(0.5):
            text += f" LIMIT {self.r.randint(1, 9)}"
        return text, True

    # ---- Changes ----

    def insert(self):
        t = self.pick(list(self.tables))
        info = self.tables[t]
        cols = [c for c in info["cols"] if c[0] in info["key"] or self.chance(0.85)]
        names = ", ".join(c for c, _ in cols)
        if self.chance(0.12):
            src, _ = self.core([], named=True, kinds=[k for _, k in cols])
            keys = " AND ".join(f"o{i} IS NOT NULL" for i, (c, _) in enumerate(cols) if c in info["key"])
            text = f"INSERT INTO {t} ({names}) SELECT * FROM ({src}) q WHERE {keys} ORDER BY " + ", ".join(str(i + 1) for i in range(len(cols)))
            return text + " ON CONFLICT DO NOTHING", False
        rows = []
        for _ in range(self.pick([1, 1, 3, 8, 20])):
            rows.append("(" + ", ".join(self.value(k, 0 if c in info["key"] else 0.15) if not (k == "int" and c in info["key"]) else str(self.r.randint(0, 60)) for c, k in cols) + ")")
        text = f"INSERT INTO {t} ({names}) VALUES {', '.join(rows)}"
        others = [c for c in info["cols"] if c[0] not in info["key"]]
        c = self.r.random()
        if c < 0.45:
            text += " ON CONFLICT DO NOTHING"
        elif c < 0.75:
            col, k = self.pick(others)
            # In SQLite, a subquery sees the rows that were stored so far, and in emsql
            # those from before the statement.
            self.plain = True
            text += f" ON CONFLICT ({', '.join(info['key'])}) DO UPDATE SET {col} = {self.pick(['excluded.' + col, self.literal(k), self.expr([(t, c, k) for c, k in info['cols']] + [('excluded', c, k) for c, k in cols], k, 1)])}"
            if self.chance(0.3):
                text += f" WHERE {self.predicate([(t, c, k) for c, k in info['cols']], 1)}"
            self.plain = False
        if self.chance(0.3):
            text += " RETURNING " + self.expr([(t, c, k) for c, k in info["cols"]], "int", 1).replace(t + ".", "")
        return text, False

    def change(self):
        t = self.pick(list(self.tables))
        info = self.tables[t]
        scope = [(t, c, k) for c, k in info["cols"]]
        where = f" WHERE {self.predicate(scope, 1)}" if self.chance(0.95) else ""
        back = " RETURNING " + ", ".join(info["key"]) if self.chance(0.3) else ""
        if self.chance(0.35):
            # SQLite cascades after every row, which changes what the rest returns.
            return f"DELETE FROM {t}{where}{'' if info['self'] else back}", False
        if self.chance(0.2) and info["key"] == ["id"]:
            return f"UPDATE {t} SET id = {self.r.randint(0, 80)} WHERE id = {self.r.randint(0, 60)}", False
        sets = self.r.sample([c for c in info["cols"] if c[0] not in info["key"]], 1)
        # SQLite can evaluate subqueries when it has changed some of the rows.
        self.plain = True
        text = f"UPDATE {t} SET " + ", ".join(f"{c} = {self.expr(scope, k, 2)}" for c, k in sets)
        self.plain = False
        return text + where + back, False

    def alter(self):
        t = self.pick(list(self.tables))
        info = self.tables[t]
        if self.chance(0.5):
            k = self.pick(list(KINDS))
            c = self.name("n")
            text = f"ALTER TABLE {t} ADD COLUMN {c} {KINDS[k]}" + (f" DEFAULT {self.literal(k)}" if self.chance(0.6) else "")
            info["cols"].append((c, k))
            return text
        i = self.r.randrange(len(info["cols"]))
        c, k = info["cols"][i]
        n = self.name("r")
        info["cols"][i] = (n, k)
        info["key"] = [n if x == c else x for x in info["key"]]
        if n in info["key"]:
            # Other statements expect parents to have a key called id.
            info["key"] = list(info["key"])
        return f"ALTER TABLE {t} RENAME COLUMN {c} TO {n}"

    def script(self, count):
        out = []
        for _ in range(self.r.randint(1, 4)):
            out.append((self.create_table(), False))
        for _ in range(self.r.randint(0, 5)):
            out.append((self.create_index(), False))
        for _ in range(6):
            out.append(self.insert())
        if self.chance(0.1):
            # Enough rows for trees with several levels.
            for t, info in self.tables.items():
                for _ in range(4):
                    row = lambda: ", ".join(str(self.r.randint(0, 4000)) if k == "int" and c in info["key"] else self.value(k, 0 if c in info["key"] else 0.1) for c, k in info["cols"])
                    out.append((f"INSERT INTO {t} VALUES {', '.join('(' + row() + ')' for _ in range(300))} ON CONFLICT DO NOTHING", False))
        while len(out) < count:
            c = self.r.random()
            if c < 0.55:
                out.append(self.query())
            elif c < 0.70:
                out.append(self.ordered_scan())
            elif c < 0.82:
                out.append(self.insert())
            elif c < 0.94:
                out.append(self.change())
            elif c < 0.96:
                out.append((self.create_index(), False))
            elif c < 0.97 and self.indexes:
                out.append((f"DROP INDEX {self.pick(self.indexes)}", False))
            elif c < 0.985:
                out.append((self.alter(), False))
            elif c < 0.987:
                out.append(("VACUUM", False))
            else:
                out.append(("CHECK", False))
        out.append(("CHECK", False))
        for t in self.tables:
            out.append((f"SELECT * FROM {t}", False))
        return out


def encode(values):
    """Returns the parameters of a statement in the form that the driver reads."""
    def one(v):
        if v is None:
            return "n"
        return {bool: "b%d", int: "i%d", float: "r%r", str: "s%s"}[type(v)] % v
    return "?" + "|".join(map(one, values)) + "\t" if values else ""


def run_sqlite(script):
    """Returns the statements that do not take too long, with their rows or error."""
    lite = sqlite3.connect(":memory:", isolation_level=None)
    lite.execute("PRAGMA foreign_keys = ON")
    lite.execute("PRAGMA case_sensitive_like = ON")
    left = [0]

    def step():
        left[0] -= 1
        return left[0] < 0

    lite.set_progress_handler(step, 10000)
    out = []
    for statement, ordered, *values in script:
        values = values[0] if values else []
        left[0] = 200
        rows, error = None, None
        if statement not in ("CHECK", "VACUUM"):
            try:
                # SQLite takes $1 for a name.
                rows = [list(r) for r in lite.execute(re.sub(r"\$(\d+)", r"?\1", statement), values).fetchall()]
            except sqlite3.Error as e:
                error = str(e)
                if "interrupted" in error:
                    continue
        out.append((statement, ordered, values, rows, error))
    return out


def run_seed(driver, seed, count):
    return run_script(driver, Gen(seed).script(count))


def run_script(driver, script):
    """Compares statements, each with whether its rows have an order, and maybe a list of parameters."""
    script = run_sqlite(script)
    stats = {"rows": 0, "errors": 0, "ok": 0, "slow": 0}
    try:
        done = subprocess.run([driver, ":memory:"], input="\n".join(encode(s[2]) + s[0] for s in script), capture_output=True, text=True, timeout=20)
    except subprocess.TimeoutExpired:
        # SQLite leaves out joins that cannot change the result, and emsql does not.
        stats["slow"] = 1
        return stats, None, None
    lines = done.stdout.splitlines()
    for i, (statement, ordered, values, want, error) in enumerate(script):
        shown = f"{statement}\nwith {values}" if values else statement
        if i >= len(lines):
            return stats, f"the driver stopped\n{done.stderr[-2000:]}", shown
        got = json.loads(lines[i])
        if statement in ("CHECK", "VACUUM"):
            if "error" in got:
                return stats, got["error"], shown
            continue
        if error:
            if "error" not in got:
                if "UNIQUE" in error and statement.startswith("UPDATE"):
                    # SQLite checks after every row and emsql after the statement.
                    # The databases differ from here on.
                    return stats, None, None
                if statement.startswith("DELETE"):
                    # The same, for rows that refer to others in their own table. SQLite also may
                    # set a column to NULL in a row that another foreign key deletes after that.
                    return stats, None, None
                return stats, f"SQLite fails: {error}\nemsql: {got['rows'][:5]}", shown
            stats["errors"] += 1
            continue
        if "error" in got:
            return stats, f"emsql fails: {got['error']}\nSQLite: {want[:5]}", shown
        a, b = got["rows"], want
        if not ordered:
            key = lambda r: [(v is not None, str(type(v)) if isinstance(v, str) else "", v if v is not None else 0) for v in r]
            a, b = sorted(a, key=key), sorted(b, key=key)
        if a != b:
            diff = next((j for j, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
            return stats, f"{len(a)} rows, SQLite has {len(b)}; first difference at {diff}\nemsql:  {a[diff:diff+3]}\nSQLite: {b[diff:diff+3]}", shown
        stats["ok"] += 1
        stats["rows"] += len(b)
    return stats, None, None


def main():
    driver = sys.argv[1]
    first, seeds, count = [int(x) for x in (sys.argv[2:] + ["1", "200", "150"][len(sys.argv) - 2:])]
    failures = 0
    total = {"rows": 0, "errors": 0, "ok": 0, "slow": 0}
    with ProcessPoolExecutor(max(1, (os.cpu_count() or 2) // 2)) as pool:
        for seed, (stats, problem, statement) in zip(range(first, first + seeds), pool.map(run_seed, repeat(driver), range(first, first + seeds), repeat(count), chunksize=4)):
            for k in total:
                total[k] += stats[k]
            if problem:
                failures += 1
                if failures <= int(os.environ.get("SHOW", "8")):
                    print(f"--- seed {seed}\n{statement}\n{problem}\n")
    print(f"{seeds} seeds, {failures} failures; {total['ok']} statements agree with {total['rows']} rows, {total['errors']} fail in both; {total['slow']} seeds were too slow")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
