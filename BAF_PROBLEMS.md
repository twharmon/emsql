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

## 4. Copying a value right after it was written is slow

An enum with a payload is written in parts of 8 bytes, but copied with loads of 16 bytes. If the write is only a few
instructions old, the processor cannot serve such a load from two pending writes, and waits until both are in the cache.
Slices and strings are copied in the same way.

```
type Value enum {
	null
	integer(i64)
	text(str)
	blob([]u8)
}

regs[1] = .integer(i)   // in one function
v := regs[1]            // in the next one: slow
switch regs[1] {        // fast, as it loads the tag and the number by themselves
case .integer(n):
```

Writing two values, and passing one of them on, takes 7.7 ns with the copy, and 4.4 ns without it. Copies in parts of 8
bytes would avoid this.

**In emsql:** a scan decodes a row into registers, and expressions read them at once. The most common operations look at the
register first (`slot_of` in `engine`), and take integers from it without a copy of the value.

## 5. `copy` moves bytes one by one if they overlap closely

If the destination is 1 to 7 bytes after the source, `copy_any` in `std/runtime/memory.baf` goes byte by byte. Moving 200
bytes:

| Distance | Time |
|---|---|
| 1, 2 or 4 bytes up | 84 ns |
| 8 bytes up | 7 ns |
| 16 bytes up | 7 ns |
| 2 bytes down | 6 ns |

Going from the end in steps of 16 or 8 bytes works for any distance, as long as each step loads all its bytes before it stores
them. Inserting into a sorted array of small numbers is a common case of this.

**In emsql:** `open_place` in `storage/btree.baf` makes room in the list of cells of a page, 2 bytes each, with a loop of its
own. That made inserts 10 % faster.

## 6. Freed memory of one size stays when nothing needs that size

The runtime keeps freed objects of up to 256 KiB for new ones of the same size, and at least 16 MiB of them in all. Those of a
size that nobody asks for again are never given back while the total is below that. A program that fills 16 MB with blocks four
times, drops them, and then makes 400,000 buffers of 4 KiB, of which it holds 8 MB:

| Blocks | Kept for reuse at the end | Committed |
|---|---|---|
| 128 KiB | 29 MB | 53 MB |
| 512 KiB, which are not kept | 22 MB | 47 MB |

There were 80 collections in between. Each could give back what was in the cache since the one before.

**In emsql:** a large sort leaves about 7 MB of such blocks behind. Blocks of 512 KiB avoid that, but take about 6 % more time
in sorts, as each page of them is new, so emsql goes on using 128 KiB.
