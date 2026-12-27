# TALOS 0.3 runtime measurements

Archived 0.3 measurements. The [current benchmark](flow.md) uses
`--no-flow` for the 0.3 configuration and includes a second library series.

The loop that scans a printable byte range improved the English ICHOR
replay by **1.11×** over the 0.2 configuration. It also improved the
standalone scanner. The ICHOR library took about 5% longer on the mixed
ten-language text. The word counter had no matches for any of the new
passes.

[Library samples](results/v03-library.json) · [CLI samples](results/v03-cli.json) ·
[Second CLI series](results/v03-recheck.json) · [0.2 measurements](loops.md)

## How to read the results

Apple M1 Pro, macOS 27.0.1 arm64, 27 December 2026. Blood 0.0.23
(`d1b78d0b`), Apple Clang 21 and LLVM tools 23.1.5. The tables show median
milliseconds over 11 runs per build after one warmup. The scripts rotate
the run order and rewind a regular input file for each process. Ratios
use unrounded medians. Values above 1 mean TALOS 0.3 was faster.

**Blood** uses the default release build. **Blood PGO** uses the upstream
profile workflow with O3 and full LTO. **Control** uses the TALOS pipeline
with its five custom optimization passes disabled. **0.2** uses the
current compiler with `--no-text --no-specialize --no-stack`. **0.3** uses
all passes. Each profiled variant trains on the same five synthetic
terminal streams of 12,000 updates, using its own collected counters.
The 0.2 comparison isolates the new passes and their interaction with
profile feedback, inlining and code layout.

## ICHOR library

The [C host](feed.c) times only feed and finish on a 120 × 32 terminal
with 1,200 history rows. It compares the final view and exported fields
of every retained cell against Blood. All builds passed the native ABI
checks. **Text** adds only the new prefix pass to 0.2. **Specialize** adds
only literal argument specialization. No stack allocation was promoted
in this application.

| Case | Blood | 0.2 | Text | Specialize | 0.3 | 0.2 / 0.3 | Blood / 0.3 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| scroll | 7.75 | 5.57 | 5.66 | 5.65 | 5.67 | 0.98× | 1.37× |
| russian | 18.54 | 12.79 | 13.05 | 12.85 | 12.93 | 0.99× | 1.43× |
| mixed | 22.80 | 14.29 | 14.54 | 14.32 | 14.70 | 0.97× | 1.55× |
| progress | 10.68 | 8.04 | 7.38 | 8.05 | 7.45 | 1.08× | 1.43× |
| repaint | 31.47 | 23.96 | 22.47 | 23.51 | 22.49 | 1.07× | 1.40× |
| agent | 31.22 | 22.56 | 22.86 | 22.37 | 22.59 | 1.00× | 1.38× |
| delete | 28.71 | 14.69 | 14.20 | 14.79 | 14.10 | 1.04× | 2.04× |
| insert | 28.94 | 13.16 | 12.57 | 12.98 | 12.63 | 1.04× | 2.29× |
| erase | 12.74 | 7.92 | 7.94 | 7.61 | 7.85 | 1.01× | 1.62× |
| cldr-10 | 88.54 | 43.27 | 45.66 | 43.45 | 45.42 | 0.95× | 1.95× |
| cldr-en | 33.88 | 23.81 | 20.76 | 23.93 | 21.41 | 1.11× | 1.58× |
| cldr-ru | 22.70 | 16.40 | 16.89 | 16.42 | 16.98 | 0.97× | 1.34× |
| cldr-hi | 117.56 | 52.61 | 54.63 | 53.06 | 53.74 | 0.98× | 2.19× |

The prefix pass recognized the scalar tail in `Row.write_run`. ICHOR
already uses SIMD for full 16-byte ASCII blocks. The additional pass
widens four bytes at a time. The specialization pass cloned
`Grid.clear_row`, `Row.paint` and both constant directions of `Row.edit`.
The individual comparisons show where the prefix check costs more than
it saves. Short runs and early multibyte input can fall back immediately.
An experimental first-byte check helped some languages but hurt other
inputs, so it is absent from this build.

## ICHOR executable

CLI measurements include startup, stdin, processing, stdout and exit.
Every variant must return success with identical nonempty stdout and
empty stderr. ICHOR emits a final JSON frame. The agent, editing and
CLDR workloads were held out of training. See the [input definitions](loops.md)
for the terminal replay and [fixture sources](README.md) for the data.

| Case | Blood | Blood PGO | Control | 0.2 | 0.3 | 0.2 / 0.3 | Blood / 0.3 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| scroll | 13.43 | 10.70 | 10.64 | 10.52 | 10.62 | 0.99× | 1.26× |
| russian | 23.53 | 20.68 | 20.77 | 16.99 | 17.10 | 0.99× | 1.38× |
| mixed | 27.36 | 23.71 | 23.59 | 17.96 | 18.39 | 0.98× | 1.49× |
| progress | 15.00 | 10.97 | 11.11 | 11.05 | 10.55 | 1.05× | 1.42× |
| repaint | 36.27 | 30.17 | 29.86 | 26.55 | 26.53 | 1.00× | 1.37× |
| agent | 36.66 | 27.88 | 28.16 | 25.33 | 25.78 | 0.98× | 1.42× |
| delete | 35.00 | 30.61 | 30.79 | 19.09 | 18.61 | 1.03× | 1.88× |
| insert | 34.57 | 31.98 | 32.11 | 17.40 | 16.91 | 1.03× | 2.04× |
| erase | 18.81 | 16.30 | 16.36 | 13.06 | 12.51 | 1.04× | 1.50× |
| cldr-10 | 92.07 | 89.94 | 90.39 | 47.80 | 49.02 | 0.98× | 1.88× |
| cldr-en | 40.62 | 27.77 | 29.18 | 32.08 | 28.87 | 1.11× | 1.41× |
| cldr-ru | 28.02 | 21.53 | 21.88 | 20.59 | 20.12 | 1.02× | 1.39× |
| cldr-hi | 121.43 | 117.17 | 116.37 | 53.47 | 56.08 | 0.95× | 2.17× |

## Standalone scanner

[examples/ascii](../examples/ascii/main.blood) is a new Blood program
written for this experiment. It counts contiguous printable byte ranges
and reports the longest one. Its only custom pass here was a 16-byte
SIMD scan. The source case repeats the verified Blood word counter files
in sorted path order to exceed 16 MiB. The binary case repeats bytes
0–255 to exactly 16 MiB. Both are held out. A separate test checks results
against a Python regular expression, including runs across read boundaries.

| Case | Blood | Blood PGO | Control | 0.2 | 0.3 | 0.2 / 0.3 | Blood / 0.3 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| scroll | 11.06 | 12.07 | 10.73 | 11.54 | 6.58 | 1.75× | 1.68× |
| agent | 19.79 | 19.74 | 19.83 | 19.91 | 16.02 | 1.24× | 1.24× |
| source | 14.01 | 13.63 | 13.89 | 13.99 | 10.65 | 1.31× | 1.32× |
| binary | 32.47 | 33.07 | 32.94 | 33.04 | 17.97 | 1.84× | 1.81× |
| cldr-10 | 23.40 | 23.64 | 23.45 | 23.40 | 13.51 | 1.73× | 1.73× |
| cldr-en | 11.10 | 10.92 | 11.02 | 11.28 | 9.73 | 1.16× | 1.14× |
| cldr-ru | 24.45 | 24.30 | 24.44 | 24.68 | 14.09 | 1.75× | 1.74× |
| cldr-hi | 24.27 | 24.36 | 24.59 | 24.30 | 13.91 | 1.75× | 1.74× |

## Blood word counter

The pinned `bwc` application runs with `-lwcmL` in a UTF-8 locale. It
already uses explicit SIMD operations. The classifier pass from 0.1
lowered one predicate in both the 0.2 and 0.3 builds.

| Case | Blood | Blood PGO | Control | 0.2 | 0.3 | 0.2 / 0.3 | Blood / 0.3 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| scroll | 7.85 | 7.65 | 7.68 | 7.49 | 7.76 | 0.97× | 1.01× |
| agent | 17.27 | 16.09 | 14.69 | 15.91 | 15.21 | 1.05× | 1.14× |
| cldr-10 | 15.53 | 15.26 | 14.97 | 15.12 | 15.02 | 1.01× | 1.03× |
| cldr-en | 9.62 | 9.41 | 9.52 | 9.29 | 9.61 | 0.97× | 1.00× |
| cldr-ru | 10.60 | 10.28 | 10.16 | 10.06 | 9.97 | 1.01× | 1.06× |
| cldr-hi | 15.06 | 14.04 | 13.85 | 13.82 | 13.81 | 1.00× | 1.09× |

## Repeat run

The [second series](results/v03-recheck.json) timed the same executables
21 times each without rebuilding. The printable-byte scanner was
**1.15–1.82×** as fast as Blood and **1.13–1.84×** as fast as 0.2. For
ICHOR, insertion was **2.07×** as fast as Blood and **1.02×** as fast as
0.2. English CLDR remained about **1.10×** as fast as 0.2. The Hindi
case took about 4% longer than 0.2. The `bwc` code sections were identical
for 0.2 and 0.3. Its timing differences do not establish a gain from
the new passes.

The [compiler test](../tests/prefix.blood.in) exercises the stack pass
on a 256-bin local histogram and checks that a returned vector remains
valid. None of the three applications matched this deliberately narrow
rule, so the application measurements do not quantify stack promotion.

## Reproduce

Use the [toolchain setup](../README.md) and
[ICHOR revision f95a260](https://github.com/Neky777/ichor/tree/f95a260a1602d658c54ad27a80e0aafa5ad07849).

```sh
make fixtures
make bench ICHOR=/path/to/ichor
python3 bench/recheck.py --ichor /path/to/ichor
```

The repeat run uses `llvm-objdump` to compare the Mach-O code sections
and verifies input and output digests against the first CLI series.
Results are specific to these inputs and this machine. The tests do not
measure graphical rendering, interactive latency or build time.
