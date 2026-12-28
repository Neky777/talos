# Using TALOS with ICHOR

TALOS 0.5.0 was tested with [ICHOR 0.13 at e80ecc6](https://github.com/Neky777/ichor/tree/e80ecc64ab2ec77d4d0276e3eb8cbdb2e61ea174)
on Apple silicon. The CLI uses a Blood executable. The macOS app links
`libichor.a` and uses the matching generated `ichor.h`. Rebuilding the CLI
alone leaves the app unchanged.

## Prepare the toolchain

Run the following from the TALOS root. If you already have a trusted
ICHOR checkout, set `ICHOR` to its absolute path and skip the clone.
Place [Blood 0.0.25](https://github.com/anomalyco/blood/releases/tag/v0.0.25)
on `PATH` with its standard library beside it, or set `BLOOD` to the
absolute path of the executable.

```sh
git clone https://github.com/Neky777/ichor.git ../ichor
export ICHOR="$(cd ../ichor && pwd -P)"
git -C "$ICHOR" checkout --detach e80ecc64ab2ec77d4d0276e3eb8cbdb2e61ea174
export BLOOD="${BLOOD:-$(command -v blood)}"
"$BLOOD" --version
./talos --version
```

The [rc3 build measurements](bench/README.md#library-build-time) use
ICHOR `7766dba` and Blood `d1b78d0b`. The [older rc1 runtime report](bench/flow.md)
uses ICHOR `f95a260`. Select the appropriate revision before a comparison.

Use Python 3.9+, Make, Apple Clang and LLVM. The tested setup uses
Apple Clang 21 and Rust 1.100.1 with the `llvm-tools` component. For
that Rust installation, the following selects the matching LLVM tools.

```sh
export TALOS_LLVM_BIN="$(rustc --print sysroot)/lib/rustlib/$(rustc -vV | awk '/^host:/ {print $2}')/bin"
"$TALOS_LLVM_BIN/opt" --version
xcrun -find llvm-profdata
make example
```

If the LLVM tools are missing from the Rust sysroot, install them with
`rustup component add llvm-tools` or set `TALOS_LLVM_BIN` to a compatible
LLVM bin directory. Library profiling also needs a matching profile
runtime. See [library profiling](README.md#build-an-embeddable-library).

## Build and check the engine without profiling

Run the remaining commands from the TALOS root. Use a temporary copy of
the current Blood sources so the upstream build writes outside ICHOR.

```sh
(
set -e
src="$(mktemp -d)"
trap 'rm -rf "$src"' EXIT
cp "$ICHOR"/*.blood "$src/"
./talos build "$src" -o build/ichor
printf 'TALOS\r\n' | build/ichor --cols 40 --rows 6 --json

./talos build "$src" --emit staticlib --entry ichor \
    --emit-header build/ichor.h -o build/libichor.a
)
clang -O2 -Ibuild "$ICHOR/tests/native.c" build/libichor.a -o build/ichor-native-test
build/ichor-native-test
make test
make check-ichor ICHOR="$ICHOR"
```

The last command compares against Blood release on malformed and valid
input, checks PTY and session behavior, and compares Unicode classifier
outputs. It requires buffer versioning on the original row writer or
checks the emitted IR for a single mutable borrow outside the loops on
ICHOR 0.12 and 0.13. The compiler now checks a mutable slice before widening the
ASCII prefix of a row. The separate flow fixture still exercises both ownership paths.
If ICHOR has changed, inspect the compiler log and revalidate any changed
matches. The code starts in [the driver](compiler/driver.py).

## Build the profiled macOS app

Use a clean ICHOR checkout and a logged-in graphical session on macOS 26+
with Metal. Training runs the local program and verification opens
disposable test windows. The fixtures command fetches pinned public
benchmark inputs and checks their hashes.

```sh
make fixtures
export RC_DIR="build/ichor-rc-$(git -C "$ICHOR" rev-parse --short HEAD)"
make ichor-rc ICHOR="$ICHOR" RC_DIR="$RC_DIR"
(cd "$RC_DIR" && shasum -a 256 -c SHA256SUMS)
```

Choose a fresh `RC_DIR` for each run. [The packaging script](bench/ichor_rc.py)
links the measured archives in disposable git snapshots of ICHOR and checks
both app bundles after extracting their ZIPs. It records the revision and
compiler digest in `manifest.json`. The output is local and ad hoc signed.
Current ICHOR builds include their license notices in the app and next
to the command-line artifacts in `Licenses/`. Older checkouts can predate
these notices. The installed app and ICHOR checkout stay untouched.

For rollback, use the matching files under `$RC_DIR/rollback/` or pass
`--no-flow` when building the CLI and library to select the 0.3 passes.
Use ICHOR's own Makefile for a stock Blood baseline. TALOS uses Blood for
language checks and LLVM for code generation. Keep ICHOR's existing
`BLOOD` setting pointed at Blood.

## What the measurements cover

[TALOS 0.5 on ICHOR 0.13](bench/v05.md) measured 1.76× stock Blood
release throughput across 13 library replays. The recipe keeps all five
training weights equal. It holds out the synthetic agent stream.

On [the earlier rc3 build](bench/rc3.md), profiled library throughput
was 1.71× the Blood release baseline across 13 replays. Both TALOS
configurations produced identical static archives.

The [rc1 measurements and raw data](bench/flow.md) cover profiled builds.
Across 13 replays the engine averaged 1.68× Blood release throughput,
including the effects of profiling. Against profiled TALOS 0.3 the ratio
was 1.03×. English CLDR took 3.3% longer. At 100 PTYs the relative echo
latencies changed with background pacing. Recheck these cases on the
target machine before making interactive performance claims.
