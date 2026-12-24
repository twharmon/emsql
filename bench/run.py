#!/usr/bin/env python3
"""Compares emsql with SQLite called from C, and with SQLite translated to Go.

Usage: bench/run.py [--full]

Without --full, this takes a few seconds and shows large differences only: one
round with 40,000 rows. With it, there are four rounds with 200,000 rows, in
which the programs take turns, and the tables have the medians. That takes a minute.

The databases are created in the current folder, so its disk is what is measured.
Needs gcc, Go and the header files of SQLite.
"""
import concurrent.futures
import glob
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
    'SQLite, Go': (['go', 'build'], f'{HERE}/go', ['bench/go/*']),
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


def row(*cells):
    print('| ' + ' | '.join(cells) + ' |')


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

    row('', *r, *(f'emsql / {name}' for name in others))
    row('---', *['---'] * (len(r) + len(others)))
    for key, label in [*NAMES.items(), ('size', 'Size of the file')]:
        show = duration if key != 'size' else lambda n: f'{n / 1e6:.1f} MB'
        row(label, *(show(v[key]) for v in r.values()), *(f"{r['emsql'][key] / r[o][key]:.1f}x" for o in others))
    tasks = [k.split()[1] for k in r['emsql'] if k.startswith('parallel')]
    print('\nReads by primary key in a transaction each, in millions per second:\n')
    row('Tasks', *tasks)
    row('---', *['---'] * len(tasks))
    for name, values in r.items():
        row(name, *(f"{values['parallel ' + t] / 1e6:.2f}" for t in tasks))

    print(f'\n{rows} rows, {rounds} round{"s" * (rounds > 1)}, {time.time() - start:.0f} s', end='')
    if rounds > 1:
        ratio, key, name = max((max(v) / min(v), k, n) for n, values in results.items() for k, v in values.items())
        print(f'; the least steady was "{key}" of {name}, with {ratio:.1f} times between its lowest and highest')
    else:
        print('; a quick look, use --full for numbers to rely on')


main()
