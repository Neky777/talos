# Contributing to TALOS

A good compiler change starts with a small Blood program. Choose a case
that shows both when the transformation should run and when the original
path must remain intact.

## Set up

Follow the [toolchain guide](README.md#build-a-program). Run these in a
trusted checkout on Apple silicon.

```sh
make example
make test
```

The [public CI job](.github/workflows/check.yml) runs the example and tests,
then regenerates the [README comparison](bench/replays.svg) with
`python3 bench/chart.py` and checks it against the tracked chart.

The tests compile and run local programs. The compiler and test harness
use the Python standard library. The [optimizer guide](OPTIMIZER.md)
maps each transformation to its implementation.

## Report a wrong result

Reduce the input to a synthetic package with a `package.blood` and a
small entry point. Include the exact command, input bytes, expected result
and observed output or exit status. Give the Blood, TALOS, Clang and LLVM
versions. Compare with upstream Blood and with the relevant
[optimization disabled](README.md#control-the-optimizer).

Remove paths, secrets and private source code. For sensitive reports,
use [SECURITY.md](SECURITY.md).

## Review an optimization

- State the preconditions and how TALOS proves them. Cover an unsupported case, an edge case and the optimized case in [tests](tests).
- Check output, side effects and traps against Blood. For vector code, include empty and short ranges, overlap and shared storage where applicable.
- For changes that affect terminal code, run `make check-ichor ICHOR=/path/to/ichor` with a trusted [checkout](ICHOR.md).
- For speed claims, include baseline flags, machine, inputs and sample counts. Keep training data separate from measured inputs. Include regressions and the [raw measurements](bench/README.md#how-to-repeat).

Document changes to the CLI or optimizer and update the [changelog](CHANGELOG.md).
Submit work you can share under the [project license](LICENSE). Preserve
[upstream notices](THIRD_PARTY.md) and keep generated binaries out of Git.
