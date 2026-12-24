# Baf problems

Bugs and limits of Baf found while building emsql. Everything here was reproduced with small programs outside emsql, on
Baf 0.0.18, Linux x86-64 (Ryzen 7 7840HS, 8 cores). Remove an entry when Baf fixes it, along with the workaround here.

No open entry is a bug that gives wrong results.

## 1. Larger buffers do not scale with tasks

Tasks that only allocate, and share nothing. Total allocations per second, in millions, with the same number of allocations
shared among the tasks:

| `make([]*Node, n)` | 1 task | 2 | 4 | 8 | 8 tasks on 0.0.17 |
|---|---|---|---|---|---|
| 16 bytes | 104 | 202 | 348 | 500 | 356 |
| 128 bytes | 85 | 137 | 197 | 236 | 85 |
| 1024 bytes | 29 | 34 | 40 | 35 | 12 |
| 4096 bytes | 9 | 13 | 14 | 12 | 12 |

0.0.18 helped a lot below 4 KiB. From 1 KiB on, more tasks still bring little, and 8 do less than 4.

**In emsql:** it matters little now. 8 tasks that read one row per transaction do 5 times as much as one.

## 2. A higher GC goal makes large allocations slower

The same program with 4096 bytes and one task:

| Goal | Allocations per second |
|---|---|
| 100 (the default) | 9.5 million |
| 1000 | 0.8 million (0.0.17: 0.24 million) |

A higher goal should trade memory for speed. More than half of the CPU time is spent in the kernel, so it is probably the
cost of touching new memory instead of reusing what is in the CPU's cache.

**In emsql:** nothing, as it leaves the goal alone.

## 3. `bytes.compare` is slower than `strings.compare` for short keys

It is fast for long slices since 0.0.18. For short ones it compares byte by byte, or checks the first byte before it calls the
runtime. With 6 bytes that differ at the last one it takes 3.5 ns, and `strings.compare` 1.8 ns. In emsql, reads through an
index took 10% longer with it.

**Workaround:** `storage.compare_keys` calls `strings.compare` with `unsafe.str_from_bytes`.

## 4. Wishes for the language

These work as SPEC.md describes.

- **`catch` cannot give a value.** `n := strconv.atoi(s) catch { 0 }` is an error, because the block must leave the function
  or loop. A default needs `n, err := ...` and an `if`.
- **A closure that uses `try`, or only returns `nil`, needs its return type written out.**
- **`[][2]str{{"a", "b"}}` is an error**, while `[][]str{{"a", "b"}}` works.
- **`_ = f()` is an error if `f` returns two values.** It has to be `_, _ = f()`.
