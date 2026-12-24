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

**In emsql:** not a reason why it trails SQLite in C. A copy of the runtime that counts allocations by size shows:

| Allocations per operation | Of 1 KiB or more | All |
|---|---|---|
| Read a row in a transaction of its own, with 1 or 8 tasks | 0 | 12 to 13 |
| Read a row by key | 0 | 4 |
| Scan or join, per row | 0 | 0 |
| Update a row | 0.01 | 7 |
| Insert a row | 0.07 | 8 |

Only one task writes at a time, so the larger buffers of inserts and updates never compete.

Small allocations do not scale fully either: one of 64 bytes takes about 9 ns with one task, and 23 ns in each of 8. That is
at most a tenth of the time of parallel reads, in which emsql is ahead of SQLite in C with 8 tasks. It was more when each
transaction made 24 allocations.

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
`@hint.cold()`. The function that reads the next row of a table is divided too: 28 % of the instructions that ran in it only
cleared the frame.

## 4. A loop variable goes to the heap when a method takes its address

```
@hint.no_inline()
fn (p *Pair) sum() i64 {
	return p.a[0] + p.b[0]
}

for _, p := range pairs {
	total += p.sum()
}
```

`sum` keeps nothing, yet each round allocates twice. `baf check --report-escapes` calls it a "per-iteration box":

| | Time per round | Allocations |
|---|---|---|
| `p.sum()` with the receiver `p *Pair` | 19.9 ns | 2 |
| `pairs[i].sum()` | 9.0 ns | 0 |
| `p.sum()` with the receiver `p Pair` | 9.6 ns | 0 |

Escape analysis finds that `pairs[i].sum()` is harmless, and could do so here.

**In emsql:** updating a row did this four times. The loops say `c := &changes[i]` now.

## 5. `defer` allocates

`defer b.mu.unlock()` puts the call on the heap, "retained until defer runs". Locking, adding 1 and unlocking takes 11.6 ns,
and 22.3 ns with `defer`. A `defer` outside of loops runs at most once, so it could have a place in the stack frame.

**In emsql:** starting a read transaction unlocks without `defer`.
