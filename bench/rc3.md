# TALOS 0.4.0-rc3 on ICHOR 0.12

[Build time](README.md#library-build-time) · [Library](results/v04-rc3-library.json) · [Library repeat](results/v04-rc3-library-repeat.json) · [CLI](results/v04-rc3-cli.json) · [CLI repeat](results/v04-rc3-recheck.json) · [PTYs](results/v04-rc3-pressure.json)

## Runtime

We built [ICHOR 7766dba](https://github.com/Neky777/ichor/tree/7766dba30ff4741ed963da7a39584cb3f1f06267)
with Blood 0.0.23 and with TALOS using profile feedback. On an Apple M1 Pro,
the geometric mean of the 13 per-workload ratios was **1.71×** for the
library and **1.58×** for the CLI. Both ratios include the effect of
profiling. The [compile time comparison](README.md#library-build-time)
times separate unprofiled builds of the same input with rc1 and rc3.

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
| scroll | 6.870 | 4.995 | 1.38× | 11.940 | 9.582 |
| russian | 17.337 | 12.110 | 1.43× | 22.395 | 15.753 |
| mixed | 22.092 | 13.352 | 1.65× | 27.191 | 16.958 |
| progress | 9.465 | 6.821 | 1.39× | 13.386 | 10.248 |
| repaint | 29.575 | 22.105 | 1.34× | 34.441 | 25.092 |
| agent | 30.204 | 20.734 | 1.46× | 35.918 | 24.100 |
| delete | 23.040 | 9.562 | 2.41× | 28.774 | 13.550 |
| insert | 25.747 | 10.456 | 2.46× | 31.732 | 14.586 |
| erase | 11.153 | 6.185 | 1.80× | 16.326 | 11.649 |
| cldr-10 | 86.040 | 41.526 | 2.07× | 89.651 | 45.766 |
| cldr-en | 30.393 | 19.846 | 1.53× | 37.614 | 28.775 |
| cldr-ru | 21.682 | 14.441 | 1.50× | 26.526 | 19.344 |
| cldr-hi | 115.371 | 50.190 | 2.30× | 118.099 | 52.518 |

## Same engine, two compilers

The [paired replay](results/v04-rc3-paired.json) compares packaged rc2 and
rc3 archives of the same engine. Both use the same Blood version, C header,
training inputs and replay host. Each archive runs once to warm up and 20
more times in alternating order. The host checks the full retained grid
on each replay. Values are medians in milliseconds. A ratio above one means
rc3 took less time. Across all 19 workloads the geometric mean was
1.040×. Small differences can be run-to-run noise.

| Replay | rc2 | rc3 | Ratio |
| --- | ---: | ---: | ---: |
| scroll | 4.855 | 4.903 | 0.990× |
| russian | 11.962 | 12.078 | 0.990× |
| mixed | 13.063 | 13.386 | 0.976× |
| progress | 7.550 | 6.957 | 1.085× |
| repaint | 23.853 | 23.307 | 1.023× |
| agent | 20.755 | 20.760 | 1.000× |
| delete | 10.724 | 10.052 | 1.067× |
| insert | 11.119 | 10.494 | 1.060× |
| erase | 7.598 | 6.418 | 1.184× |
| cldr-10 | 41.575 | 41.504 | 1.002× |
| cldr-en | 20.928 | 19.895 | 1.052× |
| cldr-ru | 15.487 | 14.620 | 1.059× |
| cldr-hi | 50.460 | 50.201 | 1.005× |
| region | 22.291 | 21.649 | 1.030× |
| region-style | 32.470 | 32.864 | 0.988× |
| delete-24 | 8.640 | 7.966 | 1.085× |
| insert-24 | 10.111 | 9.590 | 1.054× |
| delete-110 | 11.706 | 10.957 | 1.068× |
| insert-110 | 12.570 | 11.729 | 1.072× |

To repeat the comparison, build the [rc2](https://github.com/Neky777/talos/tree/e150331b0454ab595122886abb530a53eef99c66)
and rc3 packages from the pinned engine using the [ICHOR instructions](../ICHOR.md).
Supply the directories containing the verified libraries.

```sh
python3 bench/paired.py "$ICHOR" "$RC2_DIR" "$RC3_DIR"
```

## Foreground echo under load

The synthetic PTY test uses the same three archives. Each result is
the median of three p95 measurements in milliseconds. The last two columns
show median background throughput in MB/s. The producer runs without
pacing. CPU scheduling and the background rate can change between runs.
The test ends at terminal echo, before presentation on a display.

| PTYs | Blood p95 | TALOS p95 | Blood MB/s | TALOS MB/s |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 0.712 | 0.763 | 0.00 | 0.00 |
| 50 | 0.730 | 1.090 | 4.66 | 4.59 |
| 100 | 1.979 | 1.328 | 9.33 | 9.28 |

All input checks passed. The two configurations with the same static
archive also varied. These runs do not establish a general input latency
advantage.

To reproduce all runtime stages, use the [candidate build instructions](../ICHOR.md#build-the-profiled-macos-app)
with the pinned engine. See the [workload notes](README.md#how-to-repeat)
and [rc1 measurements](flow.md) for the earlier engine.
