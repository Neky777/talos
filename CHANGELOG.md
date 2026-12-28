# Changelog

This file tracks development milestones. Measurements refer to the
toolchain and source revisions recorded in each report.

## 0.5.0 · 2026-12-28

- Support Blood 0.0.25 and [ICHOR 0.13](bench/v05.md). Emit textual LLVM IR directly from the static library linker when rewriting it.
- Add `--train-weight` for per-input profile counts without duplicate executions. Merge only fresh counters for the corresponding input.
- Check moved rows, shared storage, shifts and widening against a stock Blood build. Keep the existing ownership guards and fallback paths.

## 0.4.0-rc3

- Widen four accepted bytes at a time when the compiler proves that the
  destination is a private mutable slice. Preserve the scalar restart
  position, bounds checks and copy-on-write behavior.
- Track quoted preheader labels in inlined code. Exercise both forms of
  `Vec.view_of_mut` in the static library tests.
- [Compare the packaged libraries](bench/rc3.md#same-engine-two-compilers)
  on 19 replays of the same engine. The build timer can also compare
  different code generation with native ABI checks for both outputs.

## 0.4.0-rc2

- Batch edits of LLVM shards and reuse bounded interval proofs for pure classifiers. [Building ICHOR 0.12](bench/README.md#library-build-time) took 28% less wall time in a local comparison with rc1.
- Preserve symbol and instruction boundaries during specialization and skip occupied table and clone names.
- Validate ICHOR's single-borrow row writer in raw IR and retain the flow test for older writers.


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
