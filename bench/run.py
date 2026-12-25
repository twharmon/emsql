#!/usr/bin/env python3
"""Compares emsql with SQLite called from C, and from Go with two drivers:
github.com/mattn/go-sqlite3, which calls the C library through cgo, and
modernc.org/sqlite, which is SQLite translated to Go.

Usage: bench/run.py [--full]

Without --full, this takes a few seconds and shows large differences only: one
round with 40,000 rows. With it, there are four rounds with 200,000 rows, in
which the programs take turns, and the tables have the medians. That takes a
minute and a half. The first run also compiles SQLite for mattn, in half a minute.

The databases are created in the current folder, so its disk is what is measured.
Needs gcc, Go and the header files of SQLite.
"""
import concurrent.futures
import glob
import math
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BUILD = f'{HERE}/.build'
# Column, command that builds it, its folder, and its source files.
PROGRAMS = {
    'emsql': (['baf', 'build', 'bench'], ROOT, ['baf.toml', '*.baf', '[!.]*/**/*.baf']),
    'SQLite, C': (['gcc', '-O2', 'bench/sqlite.c', '-lsqlite3', '-lpthread'], ROOT, ['bench/sqlite.c']),
    'Go, mattn': (['go', 'build', '-tags', 'mattn'], f'{HERE}/go', ['bench/go/*']),
    'Go, modernc': (['go', 'build'], f'{HERE}/go', ['bench/go/*']),
}
NAMES = {
    'insert': 'Insert a row with an index',
    'read by key': 'Read a row by primary key',
    'read by index': 'Read a row through an index',
    'range': 'Read a range of 100, per row',
    'scan': 'Scan with LIKE and sum, per row',
    'join': 'Join by primary key, per row',
    'group': 'GROUP BY into 1000 groups, per row',
    'sort': 'ORDER BY with LIMIT 1, per row',
    'sort all': 'ORDER BY of all rows, per row',
    'update': 'Update a row by primary key',
    'delete': 'Delete every other row, per row',
    'commit': 'Durable commit of one update',
}
MEMORY = {
    'insert': 'Insert all rows in one transaction',
    'read': 'Read by key, by index, ranges, scan',
    'query': 'Join, GROUP BY, ORDER BY',
    'update': 'Update all rows in one transaction',
    'parallel': 'Read with up to 16 tasks',
}
# What each test counts for in the weighted average, in percent: 70 for reading, 30 for writing.
WEIGHTS = {
    'read by key': 20, 'read by index': 12, 'parallel 8': 10, 'range': 8, 'scan': 5, 'join': 5, 'group': 4, 'sort': 3, 'sort all': 3,
    'insert': 12, 'update': 10, 'delete': 4, 'commit': 4,
}


def build(name):
    """Compiles a program, unless neither its source nor its compiler changed since."""
    command, folder, patterns = PROGRAMS[name]
    out = f"{BUILD}/{name.replace(', ', '-')}"
    files = [f for p in patterns for f in glob.glob(f'{ROOT}/{p}', recursive=True)]
    files.append(os.path.realpath(shutil.which(command[0]) or sys.exit(f'{command[0]} is not installed')))
    if not os.path.exists(out) or os.path.getmtime(out) <= max(map(os.path.getmtime, files)):
        subprocess.run([*command, '-o', out], cwd=folder, check=True)
    return out


def duration(ns):
    return f'{ns / 1e6:.1f} ms' if ns >= 1e6 else f'{ns / 1000:.2f} µs'


def average(values):
    """Returns the weighted geometric mean of the times, in ns.

    Unlike in a sum, slow operations do not count for more than fast ones, and
    the ratio of two averages is the average of the ratios."""
    times = {k: 1e9 / v if k.startswith('parallel') else v for k, v in values.items()}
    return math.exp(sum(w * math.log(times[k]) for k, w in WEIGHTS.items()) / sum(WEIGHTS.values()))


def table(header, rows):
    """Prints a Markdown table whose columns line up in plain text too."""
    widths = [max(3, *map(len, column)) for column in zip(header, *rows)]
    lines = [header, ['-' * widths[0], *('-' * (w - 1) + ':' for w in widths[1:])], *rows]
    for cells in lines:
        padded = [cells[0].ljust(widths[0]), *(c.rjust(w) for c, w in zip(cells[1:], widths[1:]))]
        print('| ' + ' | '.join(padded) + ' |')


def main():
    if sys.argv[1:] not in ([], ['--full']):
        sys.exit(__doc__)
    rows, rounds = (200000, 4) if sys.argv[1:] else (40000, 1)
    os.makedirs(BUILD, exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor() as pool:
        paths = dict(zip(PROGRAMS, pool.map(build, PROGRAMS)))

    start = time.time()
    results = {name: {} for name in PROGRAMS}
    with tempfile.TemporaryDirectory(prefix='.bench-', dir='.') as d:
        for i in range(rounds):
            for name in list(PROGRAMS)[::1 if i % 2 == 0 else -1]:
                db = f'{d}/{i}.db'
                out = subprocess.run([paths[name], db, str(rows)], stdout=subprocess.PIPE, text=True, check=True).stdout
                for line in [*out.splitlines(), f'size\t{os.path.getsize(db)}']:
                    key, value = line.split('\t')
                    results[name].setdefault(key, []).append(int(value))
                os.remove(db)
    r = {name: {k: statistics.median(v) for k, v in values.items()} for name, values in results.items()}
    others = list(PROGRAMS)[1:]

    for values in r.values():
        values['average'] = average(values)
    lines = []
    for key, label in [*NAMES.items(), ('size', 'Size of the file'), ('average', 'Weighted average of the times')]:
        show = duration if key != 'size' else lambda n: f'{n / 1e6:.1f} MB'
        lines.append([label, *(show(v[key]) for v in r.values()), *(f"{r['emsql'][key] / r[o][key]:.1f}x" for o in others)])
    table(['', *r, *(f'emsql / {name}' for name in others)], lines)
    weights = ', '.join(f"{k.replace('parallel 8', 'parallel reads with 8 tasks')} {w}" for k, w in WEIGHTS.items())
    print(f'\nThe average is a geometric mean, weighted in percent: {weights}.')
    print('\nThe most memory that the process had during each part, in MB:\n')
    table(['', *r], [[label, *(f"{v['memory ' + key] / 1e6:.0f}" for v in r.values())] for key, label in MEMORY.items()])
    tasks = [k.split()[1] for k in r['emsql'] if k.startswith('parallel')]
    print('\nReads by primary key in a transaction each, in millions per second:\n')
    table(['Tasks', *tasks], [[name, *(f"{values['parallel ' + t] / 1e6:.2f}" for t in tasks)] for name, values in r.items()])

    print(f'\n{rows} rows, {rounds} round{"s" * (rounds > 1)}, {time.time() - start:.0f} s', end='')
    if rounds > 1:
        ratio, key, name = max((max(v) / min(v), k, n) for n, values in results.items() for k, v in values.items())
        print(f'; the least steady was "{key}" of {name}, with {ratio:.1f} times between its lowest and highest')
    else:
        print('; a quick look, use --full for numbers to rely on')


main()
