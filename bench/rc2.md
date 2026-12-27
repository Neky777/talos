# TALOS 0.4.0-rc2 on ICHOR 0.12

[Build time](README.md#library-build-time) · [Library](results/v04-rc2-library.json) · [Library repeat](results/v04-rc2-library-repeat.json) · [CLI](results/v04-rc2-cli.json) · [CLI repeat](results/v04-rc2-recheck.json) · [PTYs](results/v04-rc2-pressure.json)

## Runtime

We built [ICHOR 7766dba](https://github.com/Neky777/ichor/tree/7766dba30ff4741ed963da7a39584cb3f1f06267)
with Blood 0.0.23 and with TALOS using profile feedback. On an Apple M1 Pro,
the geometric mean of the 13 per-workload ratios was **1.64×** for the
library and **1.58×** for the CLI. Both ratios include the effect of
profiling. The [compile time comparison](README.md#library-build-time)
holds the output constant and compares the two compiler revisions directly.

ICHOR now borrows the row buffer once before writing. Disabling the flow
pass produced a byte-identical static archive and the same CLI text section
on this revision. The historical `v0.3` label in the JSON means the current
driver with `--no-flow`. Differences between those runs show measurement noise.

The table uses the repeat series, one warmup and 21 timed runs per variant,
after an initial 11-run series. Values are medians in milliseconds.
The library measurement feeds bytes and finishes the parser. The CLI also
starts a process and emits a final frame. All builds agreed on the grid
or output for each replay. No window or GPU work enters these timings.

| Replay | Blood library | TALOS library | Ratio | Blood CLI | TALOS CLI |
| --- | ---: | ---: | ---: | ---: | ---: |
| scroll | 6.925 | 4.973 | 1.39× | 12.231 | 9.728 |
| russian | 17.453 | 12.045 | 1.45× | 22.645 | 16.151 |
| mixed | 22.191 | 13.218 | 1.68× | 28.389 | 18.034 |
| progress | 9.512 | 7.519 | 1.27× | 13.683 | 10.353 |
| repaint | 29.739 | 22.785 | 1.31× | 35.515 | 25.841 |
| agent | 30.225 | 20.653 | 1.46× | 36.298 | 24.352 |
| delete | 23.184 | 10.166 | 2.28× | 28.912 | 13.836 |
| insert | 26.079 | 11.014 | 2.37× | 32.215 | 14.862 |
| erase | 11.209 | 7.434 | 1.51× | 16.635 | 11.941 |
| cldr-10 | 86.079 | 41.711 | 2.06× | 90.600 | 46.386 |
| cldr-en | 30.266 | 21.180 | 1.43× | 38.230 | 29.398 |
| cldr-ru | 21.655 | 15.448 | 1.40× | 26.958 | 19.857 |
| cldr-hi | 115.184 | 50.522 | 2.28× | 119.977 | 53.222 |

## Foreground echo under load

The synthetic PTY test uses the same three archives. Each result is
the median of three p95 measurements in milliseconds. The last two columns
show median background throughput in MB/s. The producer runs without
pacing. CPU scheduling and the background rate can change between runs.
The test ends at terminal echo, before presentation on a display.

| PTYs | Blood p95 | TALOS p95 | Blood MB/s | TALOS MB/s |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 0.483 | 0.641 | 0.00 | 0.00 |
| 50 | 0.853 | 0.973 | 4.69 | 4.41 |
| 100 | 1.839 | 1.759 | 9.58 | 9.22 |

Every input was verified. TALOS took longer at 1 and 50 PTYs in this
series. At 100 PTYs it had a lower p95 and slightly lower background
throughput. The two runs with identical TALOS archives also varied.
The data do not establish a general input latency advantage.

To reproduce all runtime stages, use the [candidate build instructions](../ICHOR.md#build-the-profiled-macos-app)
with the pinned engine. See the [workload notes](README.md#how-to-repeat)
and [rc1 measurements](flow.md) for the earlier engine.
