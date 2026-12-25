"""Loses power, or fails a write, sync or read, at one point of a run. See tests/faults."""
import subprocess

from . import Problem

COUNT = 15


def run(seed, tools):
    done = subprocess.run([tools.faults, str(seed * COUNT), str(COUNT)], capture_output=True, text=True, timeout=120)
    if done.returncode:
        raise Problem((done.stdout + done.stderr)[-1500:])
    return COUNT
