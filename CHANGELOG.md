# Changelog

This file tracks development milestones. Measurements refer to the
toolchain and source revisions recorded in each report.

## Unreleased

- Lead the README with the profiled library comparison, its baseline and the full set of workloads.
- Document a clean setup with Blood and LLVM installed outside the source trees.
- Add the Apache 2.0 license for TALOS and document third-party components.
- Include ICHOR's packaging inputs in each build snapshot. Copy available app notices alongside the standalone CLI and library.
- Generate the [library comparison](bench/replays.svg) from the archived repeat samples.

## 0.4.0-rc1

- Trace buffer ownership through calls to reduce redundant detach checks.
- Reject a nonmatching first byte before entering eligible vector loops.
- Compare the CLI, native library and foreground echo under load. See [measurements and limitations](bench/flow.md).

## Earlier optimizer milestones

| Version | Focus | Evidence |
| --- | --- | --- |
| 0.3 | Byte scans, temporary storage and specialization | [Text workloads](bench/text.md) |
| 0.2 | Bulk copies, masks, fills and shifts | [Loop workloads](bench/loops.md) |
| 0.1 | Integer classifiers and lookup tables | [Baseline measurements](bench/README.md) |
