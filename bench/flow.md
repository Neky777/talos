# TALOS 0.4.0-rc1 runtime measurements

On an Apple M1 Pro, the profiled ICHOR library ran **1.68×** as fast
as Blood release across 13 replays. The CLI ran **1.58×** as fast.
The incremental speedups over the profiled 0.3 configuration were
**1.03×** in the library and **1.02×** in the CLI. These figures
are geometric means of equally weighted ratios in the repeat series.
Each replay has its own input size and mixes different operations.

[Library](results/v04-library.json) · [Library repeat](results/v04-library-repeat.json) ·
[CLI](results/v04-cli.json) · [CLI repeat](results/v04-recheck.json) ·
[PTY data](results/v04-pressure.json) · [Previous results](text.md)

## What changed

[Flow analysis](../compiler/flow.py) proved that the owned path through
ICHOR's `Row.write_run` preserves the descriptor of the cell buffer.
That proof spans three direct callees in the library and four in the
CLI. TALOS moved seven conditional detach checks in the library and six
in the CLI behind a single capacity guard. Zero capacity still runs the
original function. In the library object, the number of static calls
to the u32 buffer detach routine in `Grid.put_run` fell from eight to one.
This is a count of call sites, independent of how often they execute.
The [byte scan pass](../compiler/text.py) also tests the first byte before
setting up a vector write when it can branch directly to the loop exit.

## Method

macOS 27.0.1 arm64, Blood 0.0.23 (d1b78d0b), Apple Clang 21, LLVM tools
23.1.5, [ICHOR f95a260](https://github.com/Neky777/ichor/tree/f95a260a1602d658c54ad27a80e0aafa5ad07849).
Each cell shows median milliseconds after a warmup. The first series
uses 11 runs per build. The repeat uses 21 runs on the same binaries,
checking SHA-256 hashes. Execution order rotates. Ratios use unrounded
medians. A ratio above one favors 0.4.

**Blood** uses upstream release defaults. **Blood PGO** uses upstream O3,
full LTO and profiling. **Control** runs the TALOS CLI pipeline with all
six switches disabled. **0.3** runs the current driver with `--no-flow`.
**0.4** uses all passes. Each profiled build trains independently on the
same five synthetic workloads of 12,000 updates. The measured workloads
use 100,000 updates. Agent, editing and CLDR cases stay out of training.
The [benchmark guide](README.md) describes the pinned text sources.
The comparison to Blood release includes profiling and code generation
differences. The comparison to 0.3 isolates this release's changes and
their interaction with profile feedback.

## ICHOR library

The [host](feed.c) measures feed in 16 KiB chunks and finish, with a
120 × 32 terminal and 1,200 history rows. The timer excludes construction,
reading the input file and reading back the grid. Every build returned
the same visible state and retained cells. The separate [streaming
test](../tests/stream.c) compares 513 snapshots including dirty rows,
soft wraps, resume state, Unicode clusters and resizes at widths 1–120.

| Case | 0.3 first | 0.4 first | Blood repeat | 0.3 repeat | 0.4 repeat | Blood / 0.4 | 0.3 / 0.4 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| scroll | 5.87 | 5.19 | 7.96 | 5.83 | 5.31 | 1.50× | 1.10× |
| russian | 12.86 | 12.53 | 18.38 | 12.98 | 12.73 | 1.44× | 1.02× |
| mixed | 14.57 | 14.27 | 22.52 | 14.63 | 14.15 | 1.59× | 1.03× |
| progress | 7.47 | 7.46 | 10.77 | 7.39 | 7.39 | 1.46× | 1.00× |
| repaint | 22.56 | 22.75 | 31.05 | 22.45 | 22.54 | 1.38× | 1.00× |
| agent | 23.09 | 22.79 | 31.68 | 22.85 | 22.40 | 1.41× | 1.02× |
| delete | 13.78 | 13.44 | 27.84 | 13.88 | 13.59 | 2.05× | 1.02× |
| insert | 12.25 | 11.75 | 28.21 | 12.47 | 11.90 | 2.37× | 1.05× |
| erase | 7.72 | 7.24 | 12.85 | 7.78 | 7.29 | 1.76× | 1.07× |
| cldr-10 | 45.31 | 44.39 | 88.98 | 45.28 | 44.42 | 2.00× | 1.02× |
| cldr-en | 21.14 | 21.54 | 34.12 | 21.56 | 22.27 | 1.53× | 0.97× |
| cldr-ru | 17.15 | 15.30 | 22.75 | 17.32 | 15.71 | 1.45× | 1.10× |
| cldr-hi | 54.77 | 53.59 | 119.33 | 54.35 | 53.39 | 2.23× | 1.02× |

In both series, the largest consistent gains over 0.3 came on scrolling
and Russian CLDR. English CLDR took 3.3% longer in the repeat. Repainting
also took slightly longer. Small changes around 1.00× may be run noise.

## ICHOR executable

CLI time includes process startup, input, parsing, final frame JSON output
and exit. Every command succeeded with identical stdout and empty stderr.
ICHOR's 0.4 executable occupied 357,736 bytes, 96 more than the 0.3 build.

| Case | 0.3 first | 0.4 first | Blood repeat | 0.3 repeat | 0.4 repeat | Blood / 0.4 | 0.3 / 0.4 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| scroll | 11.41 | 11.09 | 13.83 | 11.45 | 11.09 | 1.25× | 1.03× |
| russian | 18.43 | 17.42 | 24.41 | 17.85 | 17.07 | 1.43× | 1.05× |
| mixed | 18.72 | 18.59 | 28.97 | 19.46 | 19.12 | 1.51× | 1.02× |
| progress | 11.47 | 12.16 | 15.79 | 11.67 | 11.24 | 1.41× | 1.04× |
| repaint | 29.52 | 28.45 | 36.49 | 26.35 | 26.57 | 1.37× | 0.99× |
| agent | 29.13 | 28.22 | 36.79 | 26.39 | 26.07 | 1.41× | 1.01× |
| delete | 19.65 | 18.79 | 32.98 | 17.59 | 17.19 | 1.92× | 1.02× |
| insert | 17.60 | 17.37 | 34.62 | 16.54 | 16.42 | 2.11× | 1.01× |
| erase | 13.34 | 13.04 | 19.90 | 13.60 | 13.56 | 1.47× | 1.00× |
| cldr-10 | 51.04 | 51.36 | 92.12 | 48.31 | 47.75 | 1.93× | 1.01× |
| cldr-en | 33.21 | 31.07 | 40.04 | 28.19 | 27.54 | 1.45× | 1.02× |
| cldr-ru | 21.57 | 21.25 | 27.89 | 20.35 | 19.87 | 1.40× | 1.02× |
| cldr-hi | 57.80 | 56.41 | 123.11 | 56.66 | 54.99 | 2.24× | 1.03× |

The first series also measured the upstream profiled CLI and the control.
The geometric mean ratios were 1.33× and 1.33× respectively.
Those two configurations were timed in the first series only.
In the repeat, 0.4 beat 0.3 on 12 of 13 CLI cases. Repainting took
0.8% longer. The upstream profiler reported 230 live functions without samples and zero stale functions
for ICHOR. Some TALOS checks were still running when the first CLI
series started. The repeat series ran separately. No measurements here
estimate compiler throughput or GUI frame rate.

## Other programs

The [word counter](https://github.com/anomalyco/blood/tree/f3fc22cb0beab5bef698feaf274a7d472deb61af/apps/bwc)
and [ASCII scanner](../examples/ascii) use the same CLI methodology.
Each 0.4 code section was compared against 0.3 using `llvm-objdump`.
Ratios in this table use the repeat series.

| Program | Mach-O code identical | Cases | Blood / 0.4 | 0.3 / 0.4 |
| --- | --- | ---: | ---: | ---: |
| bwc | yes | 6 | 1.06× | 1.00× |
| ascii | yes | 8 | 1.53× | 1.01× |

A timing difference on identical code does not demonstrate a compiler gain.

## PTY load

ICHOR's own `benchmarks/load.c` verifies 160 foreground keystrokes per
run with real kernel PTYs and disposable echo workers. Each row shows
the median of three runs, including the median of their individual p95s.
The measured delay ends at the foreground snapshot, before rendering.
The background columns show actual bytes processed per second. The
generator limits the offered load, so a plateau can reflect the producer.

| PTYs | Build | Echo p95, ms | Background, MB/s | Keys verified |
| ---: | --- | ---: | ---: | ---: |
| 1 | Blood | 1.2940 | 0.00 | 480 |
| 1 | 0.3 | 0.7930 | 0.00 | 480 |
| 1 | 0.4 | 0.7770 | 0.00 | 480 |
| 50 | Blood | 0.9990 | 4.97 | 480 |
| 50 | 0.3 | 0.8690 | 4.99 | 480 |
| 50 | 0.4 | 0.8080 | 4.89 | 480 |
| 100 | Blood | 0.9530 | 9.85 | 480 |
| 100 | 0.3 | 1.2870 | 10.08 | 480 |
| 100 | 0.4 | 1.2840 | 10.20 | 480 |

The first 100-PTY series showed higher echo latency than Blood. To
check variability, we repeated this load and ran the upstream `--paced`
mode, each with six runs per build. Paced mode offers 640 bytes every
8 ms to each of the 99 background terminals, a target of 7.92 MB/s.
[Repeat samples](results/v04-pressure-repeat.json) ·
[Paced samples](results/v04-pressure-paced.json)

| 100 PTYs | Build | Echo p95, ms | Before echo, ms | Feed, ms | Snapshot, ms | Background, MB/s |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| repeat | Blood | 1.6400 | 1.2580 | 0.0100 | 0.0075 | 9.79 |
| repeat | 0.3 | 1.6315 | 1.3030 | 0.0100 | 0.0070 | 9.87 |
| repeat | 0.4 | 2.0200 | 1.5870 | 0.0095 | 0.0055 | 9.95 |
| paced | Blood | 2.4500 | 1.5880 | 0.0100 | 0.0065 | 7.91 |
| paced | 0.3 | 2.4635 | 1.5500 | 0.0090 | 0.0065 | 7.90 |
| paced | 0.4 | 2.0820 | 1.3885 | 0.0095 | 0.0070 | 7.93 |

Each stage shows the median of its individual p95s. The percentiles
cannot be added together. The largest delay in the unpaced repeat came
before the echo worker wrote the byte back. The 0.4 foreground feed and
snapshot each stayed below 0.01 ms at the median p95. That leaves the
cause of the end-to-end gap unresolved. The throughput gains in the
engine do not establish lower interactive latency.

## Validation

The candidate and the 0.3 configuration each matched the release CLI on
48 differential inputs. All 27 TALOS tests passed. The source checkout
passed 106 upstream tests in a disposable copy. Native integration,
PTY, viewport, Metal, window and ZIP signature checks passed. The two
applications keep the original 0.10.0 version and build 4 metadata.

## Reproduce

Use the [project setup](../README.md) on a logged-in Apple silicon Mac
with a clean, trusted ICHOR checkout. The local app target measures ICHOR
alone. To reproduce all three programs and stage the same app checks, run
the following commands in order.

```sh
export ICHOR=/path/to/ichor
make fixtures
make test
make check-ichor
make bench
python3 bench/library.py "$ICHOR" --runs 21 --repeat build/library.json --output build/library-repeat.json
python3 bench/recheck.py --ichor "$ICHOR" --runs 21
python3 bench/pressure.py "$ICHOR"
python3 bench/pressure.py "$ICHOR" --sessions 100 --runs 6 --output build/pressure-repeat.json
python3 bench/pressure.py "$ICHOR" --sessions 100 --paced --runs 6 --output build/pressure-paced.json
python3 bench/ichor_rc.py "$ICHOR" --output build/ichor-rc
```

The packaging step uses a new directory, verifies the measured CLI, C header
and archive digests and links the GUI in a disposable git snapshot. It runs
the upstream source tests with Blood and the native, PTY, Metal and window
checks against the staged builds. Each ZIP is extracted and its ad hoc
signature checked again. Distribution signing and upload are outside this target.
