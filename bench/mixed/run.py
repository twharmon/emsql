#!/usr/bin/env python3
"""Compares emsql and SQLite in C on real-world mixed concurrent OLTP workloads.

Usage: bench/mixed/run.py [posts] [duration_ms]
Defaults: 40000 posts, 1500 ms per scenario.
"""
import glob
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
BUILD = f'{ROOT}/bench/.build'

PROGRAMS = {
    'emsql': (['baf', 'build', 'bench/mixed'], ROOT, ['baf.toml', '*.baf', '[!.]*/**/*.baf']),
    'SQLite, C': (['gcc', '-O2', 'bench/mixed/sqlite.c', '-lsqlite3', '-lpthread'], ROOT, ['bench/mixed/sqlite.c']),
}

SCENARIOS = [
    ('normal_6r2w', '6 readers + 2 writers (sync=NORMAL)'),
    ('full_6r2w', '6 readers + 2 writers (sync=FULL)'),
    ('normal_0r8w', '8 concurrent writers (sync=NORMAL)'),
    ('full_0r8w', '8 concurrent writers (sync=FULL)'),
    ('mvcc_4r4w1s', '4 readers + 4 writers + 1 slow reader (sync=NORMAL)'),
]


def build(name):
    command, folder, patterns = PROGRAMS[name]
    out = f"{BUILD}/mixed-{name.replace(', ', '-')}"
    files = [f for p in patterns for f in glob.glob(f'{ROOT}/{p}', recursive=True)]
    files.append(os.path.realpath(shutil.which(command[0]) or sys.exit(f'{command[0]} is not installed')))
    if not os.path.exists(out) or os.path.getmtime(out) <= max(map(os.path.getmtime, files)):
        subprocess.run([*command, '-o', out], cwd=folder, check=True)
    return out


def table(header, rows):
    widths = [max(3, *map(len, col)) for col in zip(header, *rows)]
    lines = [header, ['-' * widths[0], *('-' * (w - 1) + ':' for w in widths[1:])], *rows]
    for cells in lines:
        padded = [cells[0].ljust(widths[0]), *(c.rjust(w) for c, w in zip(cells[1:], widths[1:]))]
        print('| ' + ' | '.join(padded) + ' |')


def fmt_rate(n):
    return f'{n / 1e3:.1f}k/s' if n >= 1000 else f'{n}/s'


def fmt_ratio(a, b):
    if b == 0:
        return '-'
    return f'{a / b:.2f}x'


def main():
    posts = int(sys.argv[1]) if len(sys.argv) > 1 else 40000
    duration_ms = int(sys.argv[2]) if len(sys.argv) > 2 else 1500
    os.makedirs(BUILD, exist_ok=True)
    paths = {name: build(name) for name in PROGRAMS}

    results = {}
    with tempfile.TemporaryDirectory(prefix='.bench-mixed-', dir=ROOT) as d:
        for name in PROGRAMS:
            sub = f"{d}/{name.replace(', ', '-')}"
            os.makedirs(sub)
            out = subprocess.run([paths[name], sub, str(posts), str(duration_ms)], stdout=subprocess.PIPE, text=True, check=True).stdout
            r = {}
            for line in out.splitlines():
                k, v = line.split('\t')
                r[k] = int(v)
            results[name] = r

    e, s = results['emsql'], results['SQLite, C']
    rows = []
    for key, label in SCENARIOS:
        rows.append([
            f'{label} — reads',
            fmt_rate(e[f'{key} reads/s']),
            fmt_rate(s[f'{key} reads/s']),
            fmt_ratio(e[f'{key} reads/s'], s[f'{key} reads/s']),
        ])
        rows.append([
            f'{label} — writes (tx)',
            fmt_rate(e[f'{key} writes/s']),
            fmt_rate(s[f'{key} writes/s']),
            fmt_ratio(e[f'{key} writes/s'], s[f'{key} writes/s']),
        ])
    print(f'Mixed concurrent OLTP ({posts} posts, {duration_ms} ms per scenario; higher ratio = emsql faster):\n')
    table(['Scenario', 'emsql', 'SQLite, C', 'emsql / SQLite'], rows)

    mem_rows = []
    for key, label in SCENARIOS:
        mem_rows.append([
            label,
            f"{e[f'memory {key}'] / 1e6:.0f} MB",
            f"{s[f'memory {key}'] / 1e6:.0f} MB",
            f"{e[f'{key} wal_pages']}",
            f"{s[f'{key} wal_pages']}",
        ])
    print('\nPeak memory and WAL pages at end of scenario:\n')
    table(['Scenario', 'emsql mem', 'SQLite mem', 'emsql WAL', 'SQLite WAL'], mem_rows)


main()
