# Inside the TALOS optimizer

Run the examples from the TALOS root after [setting up the toolchain](README.md#build-a-program).
The driver writes its optimization decisions to the build log. Disable a pass with
the corresponding [switch](README.md#control-the-optimizer) to compare the results.

## What TALOS implements

1. Blood parses and checks the program, including ownership, then emits LLVM
   IR. TALOS keeps the upstream runtime and calling convention.
2. TALOS recognizes vector loops in Blood's original IR. For classifier
   analysis it uses LLVM's scalar replacement and early common subexpression
   elimination on a linked module to expose SSA values.
3. [The range evaluator](compiler/ranges.py) follows a symbolic integer
   through branches, PHI nodes, pure calls and bounded constant-array reads.
   It advances to the earliest possible comparison change or modular wrap.
   Every interval must return a concrete byte-sized result. A reachable
   side effect, trap, unsupported operation or exhausted budget disqualifies
   the function. No workload samples are used to infer values.
4. [Table lowering](compiler/tables.py) emits a direct lookup for small
   domains or a deduplicated page table for sparse ones. Large input tails
   share a constant result. The current heuristic limits each table to
   64 KiB, with 256 KiB of unique tables per compilation.
5. [The driver](compiler/driver.py) generates native code with optional
   profile feedback. The executable path applies rewrites to Blood's original
   shards so a newer analysis toolchain does not change the host IR dialect.

The evaluator supports a strict subset of Blood's emitted LLVM syntax.
The existing Blood frontend and LLVM backend remain required. This release
has no cross-target support, native C source bundles or general-purpose
replacement for the Blood CLI. Toolchain upgrades need fresh validation.

## Compile time and proof reuse

The [module editor](compiler/units.py) reads each temporary IR shard once
per batch and commits changed text after the passes succeed. Iteration
order determines which functions consume shared optimization budgets.
Literal searches only select candidates for anchored IR recognizers.
Specialization keeps quoted names, comments and string data intact and
reserves existing symbol names before emitting clones or tables.

For unary calls on the original symbolic input, the evaluator remembers
the last proven interval per callee and depth for that root. A hit still
charges the original instruction cost and narrows the caller's interval.
Within one SSA module, up to 4,096 proofs from depth one can also serve
as root proofs at their exact start and input width. A gap requires a new
evaluation. A root proof cannot bypass the call-depth limit in a callee.

## Buffer ownership across calls

[The flow pass](compiler/flow.py) tracks the first 24 bytes of a mutable
receiver with Blood's 64-bit Vec layout. It follows constant field offsets
and direct calls across modules. A function is eligible when every reachable
use preserves the descriptor on the nonzero-capacity path. Unknown calls,
escaping pointers, recursive dependencies and writes to the descriptor
prevent the transformation.

For a function with at least three matching copy-on-write checks, TALOS
branches once on capacity. The owned path reuses the data pointer, length
and capacity. Zero capacity calls a cold copy of the original function.
Bounds checks remain in place. A separate shortcut for widening byte scans
can take the original loop exit on the first rejected byte when the two
exit paths rejoin safely.

## Text and temporary storage

The [ASCII example](examples/ascii/main.blood) reads arbitrary bytes from
stdin. Its JSON report counts printable ASCII bytes and contiguous runs,
including runs across input chunks. It reports the first longest run's
length and zero-based byte offset.

~~~sh
./talos build examples/ascii -o build/ascii
printf 'abc \t12345\n' | build/ascii
# {"bytes":11,"printable":9,"runs":2,"longest":5,"offset":5}
~~~

The [byte scan pass](compiler/text.py) accepts a unit-stride loop with an
unsigned interval test and an early exit. A pure scan checks 16 bytes at
once. A scan that also widens accepted bytes to tagged 32-bit cells checks
four bytes before writing one full vector. The first rejected block goes
back to the scalar loop at its original index. The guard respects the
input slice length, output bounds, overflow and copy-on-write conditions.

TALOS also recognizes a mutable slice obtained from `Vec.view_of_mut`.
The borrow stays in the original program. Its descriptor must be private
and initialized on every path into the loop. The pass checks both the direct
call and the inlined form, including the empty buffer and, when present,
the capacity check and detach. The input must be read-only and disjoint
from the writes. The guard checks the available length before computing
the destination pointer. A short buffer, an incomplete group of four bytes
or a rejected byte returns control to the original loop, which retains
the exact bounds and overflow traps. Unknown IR shapes keep the scalar code.

The [prefix test](tests/test_text.py) checks every byte value, tails,
source and destination offsets, out-of-range paths and descriptor escapes.
The static-library cases also run LLVM verification after transforming
both shapes of the inlined borrow.

The [stack pass](compiler/stack.py) follows a local zero-initialized
vector's descriptor, storage and element pointers. It accepts constant
sizes with only ordinary integer accesses and matching frees. It budgets
4 KiB per function before LLVM inlining, and zeroes the storage on each
execution of the original allocation. A returned vector, resize or unknown
pointer use keeps the original allocation.

The [specializer](compiler/specialize.py) creates a bounded number of
function copies for boolean flags and repeated integer literals used in
comparisons. It preserves the original calling convention and leaves
runtime arguments on the original function. LLVM folds the constant
branches before emitting native code.

## Which loops change

For example, TALOS can compile this ordinary Blood loop into a range check
followed by four 32-bit operations at a time on arm64.

```blood
fn apply_mask(mut out: Vec<u32>, data: [u32], lo: u64, hi: u64, mask: u32) {
    for i in lo..hi { out.push(data[i] | mask) }
}
```

[The loop pass](compiler/loops.py) matches the complete loop body before
scalar replacement. It supports 8-, 16-, 32- and 64-bit integer elements
in these forms.

| Operation | Fast path |
| --- | --- |
| Append a contiguous range from a distinct vector or slice | `memcpy` |
| Append while applying an invariant AND, OR or XOR mask | 128-bit vector load, operation and store |
| Fill an existing range with a loop-invariant value | 128-bit vector stores |
| Move elements left in ascending order or right in descending order | `memmove` |

The pass checks the entire range before entering the fast path. Appends
require sufficient capacity, non-overlapping payloads and a non-wrapping
final length. They publish the length once. Fills and moves preserve
copy-on-write checks. A final partial vector uses the last full vector
inside the range. Short vector operations, growth, a required detach or
invalid bounds keep the original scalar path, including Blood's traps.
Unknown operations and unrecognized loop shapes are left to LLVM.
