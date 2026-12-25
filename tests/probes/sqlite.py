"""Compares random SQL with SQLite. See tests/sqlite/compare.py."""
import os, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "sqlite"))
import compare

from . import Problem, Slow


def run(seed, tools):
    stats, problem, statement = compare.run_seed(tools.driver, seed, 150)
    if problem:
        raise Problem(f"{statement}\n{problem}")
    if stats["slow"]:
        raise Slow()
    return stats["ok"] + stats["errors"]
