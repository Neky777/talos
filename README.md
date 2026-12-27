# TALOS

**Blood in. Machine code out.**

**Working on ICHOR?** Start with the [ICHOR integration guide](ICHOR.md).
It covers the toolchain, CLI and library builds, verification and rollback.

TALOS is an experimental optimizing compiler for Blood programs on Apple
silicon. Version **0.4.0-rc1** emits native executables and static libraries.
It uses the Blood frontend and runtime, applies its own LLVM IR passes,
then uses LLVM to generate machine code.

On an M1 Pro, the profiled ICHOR library processed 13 terminal replays
**1.68×** as fast as Blood release and **1.03×** as fast as the profiled
0.3 configuration. These are geometric means of the per-case ratios in
the 21-run repeat. The English CLDR replay took 3.3% longer than with 0.3.
[All results and raw samples](bench/flow.md) include the CLI, library and
foreground echo under PTY load. The replay ratios measure processing time
inside the engine. They do not predict a corresponding gain in frame rate.

## Build a program

Use Python 3.9+, Blood 0.0.23 with its bundled standard library, Apple Clang
and LLVM tools. The tested machine has Apple Clang 21 and the LLVM 23.1.5
tools bundled with Rust 1.100.1. No Python packages are required.

TALOS finds Blood through `--blood`, `BLOOD`, `.work/toolchain/blood` or
`PATH`, in that order. It looks for `llvm-link` and `opt` in
`TALOS_LLVM_BIN`, on PATH or in the active Rust toolchain's LLVM tools.
Static libraries also use `llvm-ar`, `llvm-dis` and `llc`.

```sh
./talos --version
./talos build examples/escape -o build/escape
printf 'Blood in. Machine code out.' | build/escape
# Blood%20in.%20Machine%20code%20out.
```

Pass a directory containing `package.blood`. The default is the current
directory. The executable build uses Clang and full link-time optimization.
All six switches work with executables and libraries. Use `--no-flow` for
the 0.3 optimization set. Add `--no-text --no-stack --no-specialize` for 0.2.

| Switch | Disabled optimization |
| --- | --- |
| `--no-flow` | Interprocedural buffer analysis and early prefix rejection |
| `--no-text` | SIMD scans and widening of byte ranges |
| `--no-stack` | Local vector allocation on the stack |
| `--no-specialize` | Function copies for literal arguments |
| `--no-loops` | Vector copies, masks, fills and shifts |
| `--no-tables` | Lookup tables for pure integer classifiers |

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

## Profile a program

For a trusted command-line tool, pass one or more representative input files.
TALOS runs the instrumented binary once per file with the package as its
working directory, merges fresh counters, and compiles the final executable.
Training executes the program with your permissions. Its normal side effects
still apply. Keep separate inputs for measuring the result.

```sh
printf 'sample input' > build/train.txt
./talos build examples/escape --train build/train.txt -o build/escape
printf 'Код + 42' | build/escape
```

Pass runtime arguments individually, for example `--arg=--json --arg=--cols
--arg=120`. Use `--timeout` for the per-input limit in seconds. Override the
host tools with `CLANG` and `LLVM_PROFDATA` when using a different Clang.

## Build an embeddable library

For a Blood namespace with C exports, TALOS links the unoptimized Blood LTO
archive into a single LLVM module, applies its optimizer, runs LLVM's O3
pipeline and emits a native position-independent archive. Blood generates
the matching C header.

```sh
./talos build "$ICHOR" --emit staticlib --entry ichor \
    --emit-header build/ichor.h -o build/libichor.a
```

To profile the library, add `--harness bench/feed.c --train build/train.txt`.
The C harness must provide a main function and consume stdin. Library
profiling uses the selected LLVM installation's `llvm-profdata` and a matching
profile runtime. The driver finds Rust's bundled `libprofiler_builtins` or
accepts an explicit `TALOS_PROFILE_RT`. The final archive needs no profiler.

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

## Verify

```sh
make test
make check-ichor ICHOR=/path/to/ichor
make fixtures
make bench ICHOR=/path/to/ichor
```

`make test` builds Blood programs, exercises the generated guards and
checks vector results against scalar expectations. The ICHOR check
compares a release build with TALOS on malformed input, overlapping row
edits, terminal sessions and every Unicode code point.
Only `make fixtures` fetches public benchmark sources and data.
See the [benchmark guide](bench/README.md) for provenance and limitations.

## Local ICHOR release candidate

Use a clean, trusted ICHOR checkout in a logged-in macOS 26+ graphical
session. Run `make fixtures` once to provision the pinned inputs.

```sh
make ichor-rc ICHOR=/path/to/ichor
(cd build/ichor-rc && shasum -a 256 -c SHA256SUMS)
```

This target runs TALOS and ICHOR checks, benchmarks both configurations,
then links the exact measured archives in disposable snapshots of ICHOR.
It exercises real PTYs, native windows and Metal. The output includes
`ICHOR.app`, its ZIP, `ichor`, `libichor.a`, `ichor.h`, hashes and a
`rollback/` directory with the 0.3 configuration. Choose a fresh
`RC_DIR` for each subsequent run. The checkout and installed app stay
untouched. Both bundles have local ad hoc signatures. Developer ID signing
and notarization are separate distribution steps.
