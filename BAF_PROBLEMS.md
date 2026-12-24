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

## 3. Passing on the result of a call is slow

When a function returns the result of another call, and that result has several parts, it takes much longer than it should.
Each function here is marked `@hint.no_inline()`:

```
fn part(b []u8, at i64, n i64) ([]u8, error) {
	return b[at:at + n], nil
}

fn wrapped(b []u8, at i64) ([]u8, error) {
	return part(b, at, 8)
}
```

| | Time per call |
|---|---|
| No second call: `return b[at:at + 8], nil` | 1.3 ns |
| `return part(b, at, 8)` | 8.2 ns |
| `return try part(b, at, 8), nil` | 3.0 ns |

`part` stores the address and the length of the slice as 8 bytes each. `wrapped` then loads both at once, as 16 bytes, to
copy them to its own result. The CPU cannot take one load from two stores that are still under way, so it waits:

```
call   part
movups -0x30(%rbp),%xmm0
movups -0x20(%rbp),%xmm1
```

`wrapped` could give `part` the place of its own result, and copy nothing.

**In emsql:** the evaluator and the cursor say `return try f(), nil` where every row passes. One such place took 10 % of a
scan.

## 4. A function clears its whole frame, whichever way it takes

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

## 5. Copying a string copies it twice

A part of a string keeps all of it in memory, so sometimes a copy is needed. The only way without `unsafe` is
`str([]u8(s))`, which allocates twice: 33 ns for 3 bytes, instead of 17 ns. A `strings.clone` would do, or the compiler
could leave out the copy in the middle.

**In emsql:** `types.own` uses `unsafe.str_from_bytes`.

## 6. Wishes for the language

These work as SPEC.md describes.

- **A closure that uses `try`, or only returns `nil`, needs its return type written out.**
- **`[][2]str{{"a", "b"}}` is an error**, while `[][]str{{"a", "b"}}` works.
