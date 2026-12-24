# Baf problems

Bugs and limits of Baf found while building emsql. Everything here was reproduced with small programs outside emsql, on
Baf 0.0.19, Linux x86-64 (Ryzen 7 7840HS, 8 cores). Remove an entry when Baf fixes it, along with the workaround here.

No open entry is a bug that gives wrong results.

## 1. Larger buffers do not scale with tasks

Tasks that only allocate, and share nothing. Total allocations per second, in millions, with the same number of allocations
shared among the tasks:

| `make([]*Node, n)` | 1 task | 2 | 4 | 8 | 8 tasks on 0.0.17 |
|---|---|---|---|---|---|
| 16 bytes | 109 | 214 | 368 | 468 | 356 |
| 128 bytes | 86 | 147 | 213 | 247 | 85 |
| 1024 bytes | 31 | 36 | 44 | 36 | 12 |
| 4096 bytes | 10 | 13 | 14 | 12 | 12 |

0.0.18 helped a lot below 4 KiB. From 1 KiB on, more tasks still bring little, and 8 do less than 4.

**In emsql:** it matters little now. 8 tasks that read one row per transaction do 5 times as much as one.

## 2. A higher GC goal makes large allocations slower

The same program with 4096 bytes and one task:

| Goal | Allocations per second |
|---|---|
| 100 (the default) | 9.8 million |
| 1000 | 0.85 million (0.0.17: 0.24 million) |

A higher goal should trade memory for speed. More than half of the CPU time is spent in the kernel, so it is probably the
cost of touching new memory instead of reusing what is in the CPU's cache.

**In emsql:** nothing, as it leaves the goal alone.

## 3. Wishes for the language

These work as SPEC.md describes.

- **A closure that uses `try`, or only returns `nil`, needs its return type written out.**
- **`[][2]str{{"a", "b"}}` is an error**, while `[][]str{{"a", "b"}}` works.
