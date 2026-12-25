# Baf problems

Bugs and limits of Baf found while building emsql. Everything here was reproduced with small programs outside emsql, on
Baf 0.0.23, Linux x86-64 (Ryzen 7 7840HS, 8 cores). Remove an entry when Baf fixes it, along with the workaround here.

No open entry is a bug that gives wrong results.

## 1. Larger buffers do not scale with tasks

Tasks that only allocate, and keep the last 16 buffers each. Total allocations per second, in millions, with the same
number of allocations shared among the tasks:

| `make([]*Node, n)` | 1 task | 2 | 4 | 8 |
|---|---|---|---|---|
| 16 bytes | 88 | 158 | 265 | 390 |
| 64 bytes | 91 | 147 | 224 | 319 |
| 128 bytes | 78 | 118 | 171 | 214 |
| 1024 bytes | 26 | 29 | 28 | 23 |
| 4096 bytes | 9.3 | 9.2 | 5.7 | 5.6 |

From 1 KiB on, more tasks bring nothing, and with 4 KiB 8 tasks do less than one does. The last row is from a program that
allocates nothing else. After the other sizes in the same process, 2 and 4 tasks reach only 2 and 1 million, less than on
0.0.22 (5 to 8 and 4). Why is not known.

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
| 100 (the default) | 9.3 million |
| 300 | 6.1 million |
| 1000 | 2.4 million |

0.0.23 fixed most of this: before, goals of 300 and 1000 gave 1 million or less. A higher goal should trade memory for speed.
What is left is probably the cost of touching new memory instead of reusing what is in the CPU's cache.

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
