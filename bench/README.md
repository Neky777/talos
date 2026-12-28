# Compiler and runtime measurements

## TALOS 0.5 on ICHOR 0.13

[Current report](v05.md) · [Reproduction instructions](../ICHOR.md#build-the-profiled-macos-app)

## Library build time

[Eight timed builds](results/v04-rc3-build.json) compared the same
ICHOR 0.12 sources with each version of TALOS. On the M1 Pro the median
fell from **4.891 s** in rc1 to **3.653 s** in rc3. The new vector path
changes the machine code. With `--compare-codegen`, all four archives from
each revision must match each other byte for byte, both revisions must emit
identical C headers, and both archives must pass the native tests. Verification
runs outside the timed builds. Omitting the flag requires identical machine
code across revisions, as in the [earlier rc2 run](results/v04-rc2-build.json).

### Earlier rc2 comparison

[Eight timed builds](results/v04-rc2-build.json) on Apple M1 Pro, macOS
27.0.1 arm64, Python 3.9.6 and Blood 0.0.23. Two ABBA rounds used the same
temporary copy of ICHOR 0.12, a new output directory for each run and
disabled Python bytecode writes. Each duration includes frontend, optimizer,
native code generation and archiving. The driver checks the full static
library and C header after each run, outside the timer.

| Compiler | Median of four builds |
| --- | ---: |
| 0.4.0-rc1 (`45d442f`) | 4.949 s |
| 0.4.0-rc2 | 3.565 s |

### Reproduce the rc3 comparison

Use a clean ICHOR checkout at `7766dba`, the toolchain in the
[ICHOR guide](../ICHOR.md) and a fresh path for the baseline checkout.

```sh
git worktree add --detach ../talos-rc1 45d442f813f807bf0dcc52bdf53a22073ab3997b
python3 bench/build_time.py "$ICHOR" ../talos-rc1 --compare-codegen
git worktree remove ../talos-rc1
```

This measures an unprofiled compile. Runtime throughput and interactive
latency have separate benchmarks below.

## Runtime measurements

See [rc3 and its paired replays](rc3.md), [rc2](rc2.md), [TALOS 0.4 rc1](flow.md) for the ownership pass, [0.3](text.md) for byte
scans and [0.2](loops.md) for bulk loops. The tables below preserve the
**0.1** baseline. The current commands compare against 0.3 and also measure
the ASCII scanner. To select the 0.1 optimization set manually, pass
`--no-flow --no-text --no-stack --no-specialize --no-loops`.

Apple M1 Pro, macOS 27.0.1 arm64, 27 December 2026. Blood 0.0.23
(`d1b78d0b`), Apple Clang 21.0.0, LLVM tools 23.1.5. Each number is the
median wall time in milliseconds after one warmup and 11 timed runs per
build. The driver rotates order and rewinds the same regular input file.
Lower is better. Ratios use unrounded medians.

## How to repeat

Use a trusted, clean [ICHOR checkout](https://github.com/Neky777/ichor/tree/f95a260a1602d658c54ad27a80e0aafa5ad07849)
and the toolchain in the [project guide](../README.md).

```sh
make fixtures
make bench ICHOR=/path/to/ichor
```

The first command fetches pinned files from the
[Blood word counter](https://github.com/anomalyco/blood/tree/f3fc22cb0beab5bef698feaf274a7d472deb61af/apps/bwc)
and [Unicode CLDR](https://github.com/unicode-org/cldr-json/tree/4d06be52b51bb2f75688d0abe55c52a66afed790/cldr-json/cldr-localenames-full/main).
[Checksums](fixtures.sha256) are verified before compilation. The second
command produces `build/results.json` and `build/library.json` and keeps the
executables for inspection. The benchmark imports the ICHOR workload
generator and compiles disposable copies of the Blood sources.

All profiled builds train on five synthetic ICHOR inputs at 12,000 updates
each. The first five ICHOR measurements use the same generator at 100,000
updates. The **agent** workload and **all CLDR** inputs are held out.
CLDR rows are actual localized language names with CRLF, repeated until
the input exceeds 8 MiB. CLDR-10 combines en, ru, ja, hi, ar, bn, ta, th,
he and zh. The workload amplifies classification costs. These are repeatable
replays, not recorded user sessions.

## Embedded ICHOR

[Raw samples](results/library.json) · [Unprofiled comparison](results/library-unprofiled.json)

The [C host](feed.c) times `ichor_feed` in 16 KiB chunks and `ichor_finish`
on a 120 × 32 terminal with 1,200 retained rows. Data loading, terminal
creation and readback are outside the timer. Each run compares the final
view and every retained row's exported cell fields byte for byte. The check
does not cover every intermediate frame or extended cluster suffix.

Release uses Blood's default release archive. Control and TALOS both train
through the C host and use LLVM 23 O3. Control disables the new compiler
pass. Only the control-to-TALOS comparison isolates its effect, including
how it changes the subsequent profile. Unprofiled library results include
a slowdown on Russian output. For the trained library the control also
beats TALOS on CLDR-ru by about 5%.

| Case | Release | Control | TALOS | Release / TALOS |
| --- | ---: | ---: | ---: | ---: |
| scroll | 8.28 | 6.08 | 6.01 | 1.38× |
| russian | 19.41 | 15.68 | 15.69 | 1.24× |
| mixed | 22.45 | 18.28 | 17.25 | 1.30× |
| progress | 10.75 | 8.35 | 8.33 | 1.29× |
| repaint | 31.55 | 23.89 | 23.73 | 1.33× |
| agent | 31.70 | 23.85 | 23.58 | 1.34× |
| cldr-10 | 89.96 | 85.43 | 43.61 | 2.06× |
| cldr-en | 34.76 | 24.89 | 24.51 | 1.42× |
| cldr-ru | 22.77 | 15.40 | 16.22 | 1.40× |
| cldr-hi | 125.70 | 118.57 | 54.67 | 2.30× |

## Executables

[Raw samples and binary sizes](results/cli.json)

The clock covers startup, stdin, processing, stdout and process exit.
Every build must produce identical stdout and exit successfully.
ICHOR outputs a final JSON frame. The unmodified `bwc` application runs
with `-lwcmL` in a UTF-8 locale.

Release is `blood build --release`. Blood PGO adds `--opt 3 --lto full`
and Blood's own profile generation and use. Blood reported zero stale
functions and partial profile coverage (230 unprofiled functions in ICHOR
and 538 in bwc). Control uses the same TALOS compilation and profile
pipeline with `--no-tables`. TALOS enables classifier lowering. The small
differences between control and TALOS for bwc do not establish a benefit
from the table pass there.

### ICHOR CLI

| Case | Release | Blood PGO | Control | TALOS | Release / TALOS |
| --- | ---: | ---: | ---: | ---: | ---: |
| scroll | 13.80 | 10.89 | 10.81 | 10.85 | 1.27× |
| russian | 23.88 | 21.22 | 20.98 | 20.17 | 1.18× |
| mixed | 27.91 | 23.74 | 23.89 | 21.48 | 1.30× |
| progress | 15.66 | 11.54 | 11.88 | 11.90 | 1.32× |
| repaint | 36.40 | 30.54 | 30.45 | 26.78 | 1.36× |
| agent | 37.52 | 29.46 | 28.85 | 27.18 | 1.38× |
| cldr-10 | 95.20 | 98.29 | 93.10 | 52.25 | 1.82× |
| cldr-en | 40.47 | 28.80 | 29.79 | 30.11 | 1.34× |
| cldr-ru | 28.07 | 21.88 | 21.95 | 19.95 | 1.41× |
| cldr-hi | 123.15 | 117.36 | 116.37 | 55.11 | 2.23× |

### bwc

| Case | Release | Blood PGO | Control | TALOS | Release / TALOS |
| --- | ---: | ---: | ---: | ---: | ---: |
| scroll | 6.63 | 6.68 | 6.27 | 6.17 | 1.08× |
| agent | 15.62 | 13.92 | 13.86 | 14.07 | 1.11× |
| cldr-10 | 15.20 | 14.51 | 14.40 | 14.54 | 1.05× |
| cldr-en | 9.01 | 8.51 | 8.65 | 8.70 | 1.04× |
| cldr-ru | 10.26 | 9.70 | 9.74 | 9.57 | 1.07× |
| cldr-hi | 15.15 | 14.26 | 13.96 | 14.21 | 1.07× |

These measurements apply to one machine, two applications and these inputs.
They do not measure a graphical terminal, PTY latency, energy or build speed.
