# TALOS 0.2 runtime measurements

This report preserves the 0.2 experiment. The [current measurements](flow.md) compare 0.4 with 0.3. See the
[0.3 report](text.md) for the comparison with 0.2.
The commands and switch names below refer to the 0.2 driver.

[Library samples](results/v02-library.json) · [CLI samples and sizes](results/v02-cli.json) · [Original 0.1 results and fixture sources](README.md)

On the Apple M1 Pro, the largest effect of the loop pass was on inserting
and deleting terminal cells. For the library, insertion took **13.12 ms**
with the pass and **28.58 ms** without it. The mixed workload improved
from **17.19 ms** to **14.36 ms**. The ten-language replay was slightly
slower with the loop pass. Most of the gain over the Blood release on
that input already came from the classifier pass.

## Method

Measured on 27 December 2026 on macOS 27.0.1 arm64 with Blood 0.0.23
(`d1b78d0b`), Apple Clang 21 and LLVM tools 23.1.5. Each cell is the
median time in milliseconds over 11 repetitions after one warmup. The
runner rotates the build order between repetitions. Both ratios use
unrounded medians. A ratio above 1 means 0.2 was faster.

- **Blood** uses the upstream release defaults. **Blood PGO** adds the
  upstream profile workflow, O3 and full LTO to the executable build.
- **Control** uses the TALOS toolchain with both custom passes disabled.
- **0.1** is a fresh build using the 0.1 optimization set (`--no-loops`).
  **0.2** enables both passes. Both train on identical inputs, collecting
  their own counters. This comparison measures the loop pass together
  with its downstream effects on inlining, profile feedback and layout.

Training uses five inputs of 12,000 updates from ICHOR's generator. The
first five tests increase this to 100,000. The agent workload, all CLDR
texts and all three editing streams are held out. Each editing stream
rewrites a 110-character line 100,000 times. Delete and insert each issue
two commands per line. Erase clears a span of 91 cells. These workloads
deliberately exercise the affected loops. They do not predict the mix of
operations in a typical interactive session.

## ICHOR library

The same [C host](feed.c) feeds 16 KiB chunks to each build of
[ICHOR](https://github.com/Neky777/ichor/tree/f95a260a1602d658c54ad27a80e0aafa5ad07849).
The timer covers feed and finish. The terminal is 120 × 32 with a history
limit of 1,200 rows. After timing, the host compares the final view and
exported cell fields for all retained rows against the release build.
Readback excludes intermediate frames and extended cluster suffixes.

| Case | Blood | Control | 0.1 | 0.2 | 0.1 / 0.2 | Blood / 0.2 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| scroll | 7.74 | 5.64 | 5.64 | 5.59 | 1.01× | 1.39× |
| russian | 18.68 | 15.02 | 15.23 | 12.86 | 1.18× | 1.45× |
| mixed | 22.59 | 18.47 | 17.19 | 14.36 | 1.20× | 1.57× |
| progress | 10.99 | 8.64 | 8.51 | 8.36 | 1.02× | 1.31× |
| repaint | 32.24 | 24.35 | 23.95 | 24.47 | 0.98× | 1.32× |
| agent | 31.51 | 23.70 | 23.34 | 22.75 | 1.03× | 1.39× |
| delete | 28.44 | 27.13 | 26.56 | 14.56 | 1.82× | 1.95× |
| insert | 29.27 | 28.61 | 28.58 | 13.12 | 2.18× | 2.23× |
| erase | 12.74 | 11.87 | 12.10 | 7.96 | 1.52× | 1.60× |
| cldr-10 | 89.19 | 84.32 | 43.55 | 44.46 | 0.98× | 2.01× |
| cldr-en | 34.47 | 25.08 | 23.43 | 23.99 | 0.98× | 1.44× |
| cldr-ru | 23.02 | 15.81 | 17.31 | 16.90 | 1.02× | 1.36× |
| cldr-hi | 120.27 | 111.95 | 52.59 | 53.21 | 0.99× | 2.26× |

The library disassembly shows a `memcpy` in `Row.archive_prefix`, two
`memmove` calls in `Row.edit` and a NEON `dup.4s` followed by 128-bit
`str q0` stores in `Row.erase`. The original scalar branches remain for
ranges that fail the guards.

## ICHOR command line

The timer includes process creation, stdin, JSON output and exit. All
variants must exit successfully with matching stdout and empty stderr.
The English CLDR replay regressed from 30.06 to 32.86 ms compared with
the 0.1 configuration. Small differences in these single-machine samples
are inconclusive.

| Case | Blood | Blood PGO | Control | 0.1 | 0.2 | 0.1 / 0.2 | Blood / 0.2 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| scroll | 14.54 | 11.45 | 11.41 | 11.49 | 11.29 | 1.02× | 1.29× |
| russian | 24.58 | 21.23 | 21.72 | 20.15 | 17.66 | 1.14× | 1.39× |
| mixed | 28.18 | 23.88 | 24.15 | 21.73 | 18.96 | 1.15× | 1.49× |
| progress | 16.00 | 11.98 | 11.96 | 12.02 | 12.05 | 1.00× | 1.33× |
| repaint | 37.22 | 30.83 | 30.54 | 27.04 | 26.97 | 1.00× | 1.38× |
| agent | 37.65 | 28.73 | 28.99 | 27.07 | 26.34 | 1.03× | 1.43× |
| delete | 33.57 | 30.58 | 30.45 | 30.31 | 18.86 | 1.61× | 1.78× |
| insert | 35.41 | 32.44 | 32.43 | 32.78 | 17.43 | 1.88× | 2.03× |
| erase | 18.98 | 16.82 | 16.84 | 16.78 | 13.74 | 1.22× | 1.38× |
| cldr-10 | 94.98 | 92.90 | 92.09 | 49.53 | 50.49 | 0.98× | 1.88× |
| cldr-en | 41.09 | 29.26 | 30.40 | 30.06 | 32.86 | 0.91× | 1.25× |
| cldr-ru | 29.21 | 23.51 | 23.25 | 21.24 | 22.29 | 0.95× | 1.31× |
| cldr-hi | 131.67 | 122.64 | 124.07 | 60.53 | 57.10 | 1.06× | 2.31× |

## Blood word counter

The second application runs with `-lwcmL` in a UTF-8 locale. No loop
matched. The 0.1 and 0.2 Mach-O `__TEXT,__text` sections were byte
identical. The large timing differences between them indicate noise in
this series. No speedup from the new pass is established for `bwc`.

| Case | Blood | Blood PGO | Control | 0.1 | 0.2 | 0.1 / 0.2 | Blood / 0.2 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| scroll | 18.41 | 15.58 | 15.54 | 19.96 | 14.64 | 1.36× | 1.26× |
| agent | 35.24 | 31.36 | 29.78 | 32.37 | 34.37 | 0.94× | 1.03× |
| cldr-10 | 30.69 | 26.73 | 30.63 | 28.65 | 29.47 | 0.97× | 1.04× |
| cldr-en | 22.98 | 21.98 | 21.69 | 22.93 | 24.77 | 0.93× | 0.93× |
| cldr-ru | 18.53 | 21.56 | 20.02 | 21.42 | 26.27 | 0.82× | 0.71× |
| cldr-hi | 29.84 | 30.05 | 30.29 | 30.21 | 31.40 | 0.96× | 0.95× |

## Second series

The [repeat run](results/v02-recheck.json) timed the same three
executables for each application over 21 repetitions after a warmup.
The runner checked the input and output digests against the first series.
For ICHOR, the speedups over Blood were **1.99×** for insert, **1.74×**
for delete and **1.49×** for mixed. English CLDR remained slower than the
0.1 configuration at 32.49 versus 30.42 ms. For `bwc`, the ratios over
Blood ranged from **0.97× to 1.10×**.

## Reproduce

Use the [toolchain instructions](../README.md) and the pinned ICHOR
revision above. Only the fixture step downloads the public data.

```sh
make fixtures
python3 bench/library.py /path/to/ichor
python3 bench/compare.py --ichor /path/to/ichor --output build/loops-cli.json
python3 bench/recheck.py --ichor /path/to/ichor
```

The scripts write `build/library.json`, `build/loops-cli.json` and
`build/loops-recheck.json`. The repeat run uses `llvm-objdump` from the
selected LLVM toolchain. Keep the executables in place between runs.
These results measure the compiled engine and command-line programs.
They do not measure graphical rendering, interactive latency or build time.
