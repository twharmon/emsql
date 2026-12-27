#!/usr/bin/env python3
"""Looks for mistakes with random tests, for as long as you like. Needs only Python 3 and Baf.

    tests/check.py                         # all probes, 10 seconds each
    tests/check.py --seconds 600 --seed random
    tests/check.py damage --seed 411 --count 1

Probes:
    sqlite     random SQL gives the same results as in SQLite
    params     so do statements that run again with other parameters
    garbled    SQL without sense gives errors, and leaves the database sound
    alter      changed tables are sound, and a dump of them makes the same database
    decimals   exact numbers agree with those of Python
    documents  JSON functions agree with the same in Python
    damage     files with wrong content give errors
    faults     no commit is lost or half there after a power loss or an I/O error
    crash      the same after a process was killed

A problem comes with the seed that shows it. The last two depend on timing or keep files, which
are then in .check/failed. When you fix a problem, add an ordinary test for it.
"""
import argparse, importlib, itertools, os, random, shutil, subprocess, sys, tempfile, time
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
import probes

NAMES = ["sqlite", "params", "garbled", "alter", "decimals", "documents", "damage", "faults", "crash"]
PROGRAMS = {"driver": "tests/sqlite/driver", "shell": "cmd/emsql", "crash": "tests/crash", "faults": "tests/faults"}
MOST_SHOWN = 5


def attempt(name, seed, tools):
    """Returns the seed, the number of cases, whether it was too slow, and a problem with its files."""
    try:
        return seed, importlib.import_module("probes." + name).run(seed, tools), False, None, ()
    except probes.Slow:
        return seed, 0, True, None, ()
    except probes.Problem as e:
        return seed, 0, False, str(e), e.files
    except Exception as e:
        return seed, 0, False, f"{type(e).__name__}: {e}", ()


def run_probe(pool, jobs, name, args, tools, first):
    end = time.monotonic() + args.seconds
    seeds = itertools.count(first) if args.count is None else iter(range(first, first + args.count))
    is_over = lambda: args.count is None and time.monotonic() >= end
    done = cases = slow = failures = 0
    running = set()
    while True:
        while len(running) < jobs * 2 and not is_over() and failures < MOST_SHOWN:
            seed = next(seeds, None)
            if seed is None:
                break
            running.add(pool.submit(attempt, name, seed, tools))
        if not running:
            break
        finished, running = wait(running, return_when=FIRST_COMPLETED)
        for f in finished:
            seed, n, is_slow, problem, files = f.result()
            done += 1
            cases += n
            slow += is_slow
            if problem:
                failures += 1
                print(f"--- {name}, seed {seed}\n{problem}\n", flush=True)
                for file in files:
                    os.makedirs(args.keep, exist_ok=True)
                    print("kept", shutil.copy(file, args.keep), flush=True)
    note = f", {slow} too slow" if slow else ""
    print(f"{name:10} {'FAILED' if failures else 'ok':6} {done} seeds from {first}, {cases} cases{note}", flush=True)
    if done == slow:
        print(f"{name} has checked nothing")
        return False
    return failures == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("probe", nargs="*", metavar="probe", help="which to run; without any, all of them")
    parser.add_argument("--seconds", type=float, default=10, help="for each probe")
    parser.add_argument("--count", type=int, help="how many seeds, in place of a time")
    parser.add_argument("--seed", default="1", help="the first seed, or `random`")
    parser.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    parser.add_argument("--keep", default=os.path.join(ROOT, ".check", "failed"), help="where files of failures go")
    args = parser.parse_args()
    for name in args.probe:
        if name not in NAMES:
            parser.error(f"there is no probe {name}; there are {', '.join(NAMES)}")
    first = random.randrange(1, 10 ** 9) if args.seed == "random" else int(args.seed)

    with tempfile.TemporaryDirectory(prefix="emsql-check-") as directory:
        tools = probes.Tools(directory)
        builds = [subprocess.Popen(["baf", "build", path, "-o", os.path.join(directory, program)], cwd=ROOT) for program, path in PROGRAMS.items()]
        if any([b.wait() for b in builds]):
            sys.exit("cannot build the programs")
        with ProcessPoolExecutor(args.jobs) as pool:
            results = [run_probe(pool, args.jobs, name, args, tools, first) for name in args.probe or NAMES]
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
