"""Each probe has run(seed, tools), which does random things that follow from the seed.

It returns how many cases it had, and raises Problem if emsql did something wrong.
"""
import json, os, subprocess


class Problem(Exception):
    def __init__(self, text, files=()):
        super().__init__(text)
        self.files = files  # to keep, for problems that the seed does not bring back


class Slow(Exception):
    """A script took too long, which says nothing about whether it is right."""


class Tools:
    """The programs that the probes use, and a directory for their files."""

    def __init__(self, directory):
        self.directory = directory
        self.driver, self.shell, self.crash, self.faults = (os.path.join(directory, n) for n in ("driver", "shell", "crash", "faults"))

    def path(self, name):
        return os.path.join(self.directory, name)


def remove(*paths):
    for path in paths:
        for file in (path, path + "-wal"):
            if os.path.exists(file):
                os.remove(file)


def drive(tools, statements, path=":memory:", timeout=30):
    """Runs statements and returns, for each, {"rows": [...]} or {"error": "..."}."""
    text = "".join(s.replace("\n", " ") + "\n" for s in statements)
    try:
        done = subprocess.run([tools.driver, path], input=text, capture_output=True, text=True, errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        raise Slow()
    # Not splitlines(), which also splits at characters that can be inside a string.
    lines = done.stdout.split("\n")[:-1]
    if done.returncode or len(lines) != len(statements):
        after = statements[len(lines)] if len(lines) < len(statements) else ""
        raise Problem(f"the driver stopped with code {done.returncode} {after[:300]}\n{done.stderr[-1500:]}")
    return [json.loads(line) for line in lines]
