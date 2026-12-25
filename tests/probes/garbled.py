"""Runs SQL whose tokens were mixed up. Every statement must work or give an error."""
import os, random, re, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "sqlite"))
import compare

from . import Problem, drive

TOKENS = """DECIMAL '1.5'|DATE '2024-01-01'|JSON '[1]'|TIMESTAMP '9999-01-01'|uuid()|CAST(|->|->>|9223372036854775807|-9223372036854775808
1e308|''|x''|NULL|(|(|)|,|"|é|*|-|/|%|ANY|json_set(|round(|substr(|sum(|count(*)|$1|:a|LIMIT|OFFSET|GROUP BY|ORDER BY 1|DISTINCT
IN|NOT|CASE|WHEN|END|EXISTS (SELECT 1)|ALTER|LEFT JOIN""".replace("\n", "|").split("|") + ["||"]


def garble(r, statement):
    tokens = re.findall(r"'(?:[^']|'')*'|\w+|\S", statement)
    for _ in range(r.choice([1, 1, 2, 3])):
        i = r.randrange(len(tokens))
        k = r.random()
        if k < 0.3:
            tokens[i] = r.choice(TOKENS)
        elif k < 0.5:
            tokens.insert(i, r.choice(TOKENS))
        elif k < 0.7 and len(tokens) > 1:
            del tokens[i]
        elif k < 0.85:
            tokens[i] = r.choice(tokens)
        else:
            j = r.randrange(len(tokens))
            tokens[i], tokens[j] = tokens[j], tokens[i]
    return " ".join(tokens)


def run(seed, tools):
    r = random.Random(seed)
    out = []
    for statement, _ in compare.Gen(seed).script(40):
        out.append(statement)
        if statement not in ("CHECK", "VACUUM"):
            out += [garble(r, statement) for _ in range(3)]
    out.append("CHECK")
    for statement, answer in zip(out, drive(tools, out, timeout=10)):
        if statement == "CHECK" and "error" in answer:
            raise Problem(answer["error"])
    return len(out)
