"""Compares exact numbers with the ones of Python, which have any number of digits."""
import random, struct
from decimal import ROUND_HALF_UP, Context, Decimal, localcontext
from fractions import Fraction

from . import Problem, drive

COUNT = 1500
END = 10 ** 18  # A DECIMAL has at most 18 digits.


def decimal(r):
    digits = r.choice([0, 1, 2, 3, 5, 9, 12, 17, 18])
    units = r.randrange(10 ** r.randint(0, digits)) if digits else 0
    if r.random() < 0.15:
        units = r.choice([10 ** 17, END - 1, 5 ** r.randint(0, 18), 0, 10 ** r.randint(0, 17)])
    if r.random() < 0.5:
        units = -units
    return Decimal(units).scaleb(-r.choice([0, 0, 1, 2, 2, 4, 6, 17, 18, r.randint(0, 18)]))


def real(r):
    k = r.random()
    if k < 0.3:
        return round(r.uniform(-1000, 1000), r.randint(0, 4))
    if k < 0.5:
        return r.randint(-1000, 1000) / 2 ** r.randint(0, 12)
    if k < 0.7:
        return r.uniform(-1, 1) * 10 ** r.randint(-25, 25)
    f = float(decimal(r))
    if k < 0.9 or f == 0:
        return f
    # The next REAL after or before one that is close to a DECIMAL.
    return struct.unpack("<d", struct.pack("<q", struct.unpack("<q", struct.pack("<d", f))[0] + r.choice([-1, 1])))[0]


def scale(d):
    return max(0, -d.as_tuple().exponent)


def with_scale(d, digits, rounding=None):
    return d.quantize(Decimal(1).scaleb(-digits), rounding)


def units(d):
    return abs(int(d.scaleb(scale(d))))


def fit(d):
    """Drops zeros at the end until d has at most 18 digits. Returns None if it cannot."""
    while scale(d) > 18 or units(d) >= END:
        if scale(d) == 0 or with_scale(d, scale(d) - 1) != d:
            return None
        d = with_scale(d, scale(d) - 1)
    return d


def divide(a, b):
    quotient = Fraction(a) / Fraction(b)
    least = max(scale(a), scale(b))
    for digits in range(max(least, 6), -1, -1):
        exact = abs(quotient) * 10 ** digits
        if int(exact) < END:
            rounded = int(exact + Fraction(1, 2))
            if rounded < END and (digits >= least or exact.denominator == 1):
                return Decimal(rounded if quotient > 0 else -rounded).scaleb(-digits)
            return None
    return None


def order(a, b):
    return (a > b) - (a < b)


def text(d):
    return None if d is None else format(abs(d) if d == 0 else d, "f")


def sql(v):
    if isinstance(v, Decimal):
        return f"DECIMAL '{v:f}'"
    t = repr(v)
    return t if "." in t or "e" in t else t + ".0"


def case(r):
    """Returns a statement and its result, which is None for an error."""
    a, b, f = decimal(r), decimal(r), real(r)
    kind = r.choice(["add", "multiply", "divide", "compare", "compare real", "round", "cast", "to real", "rest"])
    if kind == "add":
        op = r.choice("+-")
        return f"SELECT CAST({sql(a)} {op} {sql(b)} AS TEXT)", text(fit(with_scale(a + b if op == "+" else a - b, max(scale(a), scale(b)))))
    if kind == "multiply":
        return f"SELECT CAST({sql(a)} * {sql(b)} AS TEXT)", text(fit(with_scale(a * b, scale(a) + scale(b))))
    if kind == "divide":
        return f"SELECT CAST({sql(a)} / {sql(b)} AS TEXT)", text(divide(a, b)) if b else None
    if kind == "compare":
        if r.random() < 0.3:
            b = a
        return f"SELECT CASE WHEN {sql(a)} < {sql(b)} THEN -1 WHEN {sql(a)} = {sql(b)} THEN 0 ELSE 1 END", order(a, b)
    if kind == "compare real":
        if r.random() < 0.3:
            f = float(a)
        return (
            f"SELECT CASE WHEN x < y THEN -1 WHEN x = y THEN 0 ELSE 1 END FROM (SELECT {sql(a)} AS x) a JOIN (SELECT CAST({sql(f)} AS ANY) AS y) b ON TRUE",
            order(Fraction(a), Fraction(f)),
        )
    if kind == "round":
        digits = r.randint(0, 18)
        out = with_scale(a, digits, ROUND_HALF_UP) if digits < scale(a) else a
        return f"SELECT CAST(round({sql(a)}, {digits}) AS TEXT)", text(out) if units(out) < END else None
    if kind == "cast":
        total = r.randint(1, 18)
        digits = r.randint(0, total)
        out = with_scale(Decimal(repr(f)), digits, ROUND_HALF_UP)
        return f"SELECT CAST(CAST({sql(f)} AS DECIMAL({total}, {digits})) AS TEXT)", text(out) if units(out) < 10 ** total else None
    if kind == "to real":
        return f"SELECT CAST({sql(a)} AS REAL)", float(a)
    if b == 0:
        return f"SELECT {sql(a)} % {sql(b)}", None
    digits = max(scale(a.normalize()), scale(b.normalize()))
    fits = all(abs(int(x.scaleb(digits))) < END for x in (a, b))
    return f"SELECT {sql(a)} % {sql(b)} = {sql(a % b)}", True if fits else None


def run(seed, tools):
    r = random.Random(seed)
    with localcontext(Context(prec=80)):
        cases = [case(r) for _ in range(COUNT)]
    for (statement, want), answer in zip(cases, drive(tools, [s for s, _ in cases])):
        got = answer["rows"][0][0] if "rows" in answer else None
        if got != want:
            raise Problem(f"{statement}\nwant {want}\ngot  {answer}")
    return len(cases)
