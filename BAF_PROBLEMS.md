# Baf problems

Bugs and limits of Baf found while building emsql. Everything here was reproduced with small programs outside emsql, on
Baf 0.0.20, Linux x86-64 (Ryzen 7 7840HS, 8 cores). Remove an entry when Baf fixes it, along with the workaround here.

No open entry is a bug that gives wrong results.

## 1. Larger buffers do not scale with tasks

Tasks that only allocate, and share nothing. Total allocations per second, in millions, with the same number of allocations
shared among the tasks:

| `make([]*Node, n)` | 1 task | 2 | 4 | 8 | 8 tasks on 0.0.17 |
|---|---|---|---|---|---|
| 16 bytes | 114 | 223 | 390 | 431 | 356 |
| 128 bytes | 93 | 137 | 187 | 181 | 85 |
| 1024 bytes | 30 | 35 | 41 | 33 | 12 |
| 4096 bytes | 8 | 12 | 16 | 12 | 12 |

0.0.18 helped a lot below 4 KiB. From 1 KiB on, more tasks still bring little, and 8 do less than 4.

**In emsql:** it matters little now. 8 tasks that read one row per transaction do 5 times as much as one.

## 2. A higher GC goal makes large allocations slower

The same program with 4096 bytes and one task:

| Goal | Allocations per second |
|---|---|
| 100 (the default) | 10.5 million |
| 300 | 1.0 million |
| 1000 | 0.8 million |

A higher goal should trade memory for speed. More than half of the CPU time is spent in the kernel, so it is probably the
cost of touching new memory instead of reusing what is in the CPU's cache.

**In emsql:** nothing, as it leaves the goal alone.

## 3. A function clears its whole frame, whichever way it takes

Baf sets all places for references in a stack frame to zero before the first call that needs them. A function with a cheap
case that makes a call, and a rare one with many strings, pays for the rare one each time:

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

Adding up a tree without names takes 3.0 ns per node, and 2.0 ns with the last part in a function of its own that is marked
`@hint.no_inline()`. Without the mark, Baf puts it back. A large `switch` suffers most: the evaluator of emsql cleared 480
bytes in each call, also to return a constant, which took 12 % of a scan.

It would help to clear only what the way taken needs, or not to inline a function where that makes the frame much larger.

**In emsql:** the larger cases of the evaluator are functions with `@hint.no_inline()`, and those that make errors have
`@hint.cold()`.
