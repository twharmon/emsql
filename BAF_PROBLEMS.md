# Baf problems

Bugs and limits of Baf found while building emsql. Everything here was reproduced with small programs outside emsql, on
Baf 0.0.22, Linux x86-64 (Ryzen 7 7840HS, 8 cores). Remove an entry when Baf fixes it, along with the workaround here.

No open entry is a bug that gives wrong results.

## 1. Larger buffers do not scale with tasks

Tasks that only allocate, and keep the last 16 buffers each. Total allocations per second, in millions, with the same
number of allocations shared among the tasks:

| `make([]*Node, n)` | 1 task | 2 | 4 | 8 |
|---|---|---|---|---|
| 16 bytes | 103 | 152 | 306 | 446 |
| 64 bytes | 94 | 162 | 233 | 314 |
| 128 bytes | 77 | 115 | 175 | 221 |
| 1024 bytes | 27 | 29 | 28 | 24 |
| 4096 bytes | 7 | 6 | 4 | 3 |

From 1 KiB on, more tasks bring nothing, and with 4 KiB 8 tasks do less than half of what one does.

**In emsql:** not a reason why it trails SQLite in C. A copy of the runtime that counts allocations by size showed, on
0.0.20 and before emsql made fewer of them:

| Allocations per operation | Of 1 KiB or more | All |
|---|---|---|
| Read a row in a transaction of its own, with 1 or 8 tasks | 0 | 12 to 13 |
| Read a row by key | 0 | 4 |
| Scan or join, per row | 0 | 0 |
| Update a row | 0.01 | 7 |
| Insert a row | 0.07 | 8 |

Only one task writes at a time, so the larger buffers of inserts and updates never compete.

Small allocations do not scale fully either: one of 64 bytes takes about 11 ns with one task, and 25 ns in each of 8. That is
a small part of the time of parallel reads, in which emsql is ahead of SQLite in C.

## 2. A higher GC goal makes large allocations slower

The same program with 4096 bytes and one task:

| Goal | Allocations per second |
|---|---|
| 100 (the default) | 7 million |
| 300 | less than 1 million |
| 1000 | less than 1 million |

A higher goal should trade memory for speed. More than half of the CPU time is spent in the kernel, so it is probably the
cost of touching new memory instead of reusing what is in the CPU's cache.

**In emsql:** nothing, as it leaves the goal alone.

## 3. A rare case makes the common one of a function slower

0.0.22 no longer clears stack frames, which was most of this problem. What is left: a function with a cheap case that makes
a call, and a rare one with many strings, is slower than two functions:

```
fn mixed(n *Node) i64 {
	if n.left != nil {
		return mixed(n.left) + mixed(n.right) + n.value
	}
	if n.names == nil {
		return n.value
	}
	// ... a dozen strings made from n.names
}
```

Adding up a tree without names takes 2.3 ns per node, and 1.7 ns with the last part in a function of its own that is marked
`@hint.no_inline()`.

**In emsql:** the larger cases of the evaluator are functions with `@hint.no_inline()`. Without the marks, scans and sorts are
about 5 % slower, though reads by key are a little faster. Those that make errors have `@hint.cold()`.

## 4. Buffers of 4 KiB and more take up to half as much memory again

A program that keeps 64 MiB of buffers of one size, and asks `gc.footprint()` after `gc.collect()`:

| `make([]u8, n)` | Committed for 64 MiB |
|---|---|
| 3936 bytes | 67 MiB |
| 4096 bytes | 86 MiB |
| 8192 bytes | 96 MiB |
| 16384 bytes | 80 MiB |
| 65536 bytes | 68 MiB |

A span has 16 KiB with its header, so only three buffers of 4096 bytes fit, and the rest is lost. Larger buffers seem to
get their header in front, which costs one more page of the kernel each. Powers of 2 are the usual sizes of buffers.

**In emsql:** pages have 4096 bytes unless `Options` says otherwise, so a quarter of the memory for them is lost. Pages of
8192 bytes would lose a third.
