<h1 align="center">TALOS</h1>

<p align="center"><strong>Blood in. Machine code out.</strong></p>

<p align="center">
  <a href="#build-a-program">Quick start</a> ·
  <a href="OPTIMIZER.md">Inside the optimizer</a> ·
  <a href="ICHOR.md">Build ICHOR</a> ·
  <a href="bench/rc3.md">Benchmarks</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

<p align="center">Created by <a href="https://github.com/Neky777">Neky</a> for the NEKYIA toolchain</p>

TALOS is an experimental optimizing compiler for **Blood on Apple silicon**.
It uses the Blood frontend and runtime, rewrites LLVM IR with passes
written in Python, then uses LLVM to generate native executables and static
libraries. The current version is **0.5.0**.

## Performance on ICHOR

On an Apple M1 Pro, the profiled library processed 100,000 synthetic agent
updates in **18.64 ms**. The same ICHOR 0.13 source built with Blood 0.0.25
release defaults took **28.06 ms**. Across 13 workloads, the geometric mean
speedup was **1.76×**. Each bar starts at parity (1×).

[![ICHOR library throughput ratios, from 1.31× for scroll to 2.91× for insert.](bench/replays.svg)](bench/v05.md)

The C host measures parsing and screen updates in memory. These ratios include
profile feedback. [Measurements](bench/v05.md) · [Raw samples](bench/results/v05-library-repeat.json) · [Earlier results](bench/rc3.md)

## Build a program

Use Python 3.9+, [Blood 0.0.25](https://github.com/anomalyco/blood/releases/tag/v0.0.25)
with its bundled standard library, Apple Clang and LLVM tools. The example
uses Make. Python's standard library is sufficient.

```sh
git clone https://github.com/Neky777/talos.git
cd talos
./talos --version
make example
```

The example compiles a [percent encoder](examples/escape/main.blood). Look for
`escape_escape.unreserved` in the build log. TALOS converts that function
into a 256-byte lookup table. The last line is the output of the compiled program.

```text
Blood%20in.%20Machine%20code%20out.
```

### Find the toolchain

The tested setup uses Apple Clang 21 and LLVM 23.1.5 from Rust 1.100.1.
If you manage Rust with rustup, `rustup component add llvm-tools`
installs the LLVM tools for the active toolchain.

TALOS finds Blood through `--blood`, `BLOOD`, `.work/toolchain/blood` or
`PATH`, in that order. It looks for `llvm-link` and `opt` in
`TALOS_LLVM_BIN`, on PATH or in the active Rust toolchain's LLVM tools.
Static libraries also use `llvm-ar` and `llc`. The test suite uses `llvm-dis`.

You can also run the compiler directly.

```sh
./talos build examples/escape -o build/escape
printf 'a b' | build/escape
# a%20b
```

## Control the optimizer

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

See [Inside the optimizer](OPTIMIZER.md) for the matching rules, examples and fallback paths.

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

To favor one workload without repeating program side effects, give each
`--train` a weight from 1 through 1000, in input order. With no weights,
all inputs count equally. This also works with a static library harness.

```sh
printf 'https://example.org/a b' > build/url.txt
./talos build examples/escape -o build/escape \
    --train build/train.txt --train-weight 1 \
    --train build/url.txt --train-weight 3
```

The instrumented program runs twice here. The profile merger gives the
second input three times its original counter values.

Pass runtime arguments individually, for example `--arg=--json --arg=--cols
--arg=120`. Use `--timeout` for the per-input limit in seconds. Override the
host tools with `CLANG` and `LLVM_PROFDATA` when using a different Clang.

## Build an embeddable library

Set `ICHOR` to the absolute path of a trusted [ICHOR checkout](ICHOR.md#prepare-the-toolchain).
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

## Verify

```sh
make test
make check-ichor ICHOR=/path/to/ichor
make fixtures
make bench ICHOR=/path/to/ichor
```

The first command runs the compiler test suite.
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

## Contributing

See [contribution guidelines](CONTRIBUTING.md), [security reporting](SECURITY.md)
and [version history](CHANGELOG.md). The current target is Apple silicon.
The [optimizer guide](OPTIMIZER.md) describes supported input and toolchain limits.

## License

Copyright 2026 [Neky](https://github.com/Neky777).
TALOS source code is available under the [Apache License 2.0](LICENSE).
See [NOTICE](NOTICE) and [third-party terms](THIRD_PARTY.md) for toolchains,
runtime components and benchmark inputs.
