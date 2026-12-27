# Third-party material

The [Apache License 2.0](LICENSE) covers TALOS's original compiler passes, driver,
tools, examples and documentation. Dependencies and data keep their upstream terms.

## Compiler and output

- [Blood 0.0.23](https://github.com/anomalyco/blood/releases/tag/v0.0.23) supplies the
  frontend, standard library and runtime. The compiler archive ships its MIT
  `LICENSE`, `THIRD-PARTY-NOTICES.md` and `UNICODE-LICENSE.txt`.
- [LLVM](https://llvm.org/docs/DeveloperPolicy.html#license) supplies tools including
  `opt`, `llvm-link` and `llc`. Apple Clang links the executable builds.
- The toolchains are installed separately. When redistributing an executable or
  library, check which runtime and other third-party components it contains and
  include the corresponding license notices. Review the licenses of the input
  program as well.

## Tests and measurements

The [ICHOR integration](ICHOR.md) reads a separate checkout. Its code and Aion
artwork have their own terms. The [fixture downloader](bench/fetch.py) retrieves
a pinned [Blood word-count example](https://github.com/anomalyco/blood/tree/f3fc22cb0beab5bef698feaf274a7d472deb61af/apps/bwc)
and [Unicode CLDR JSON data](https://github.com/unicode-org/cldr-json/tree/4d06be52b51bb2f75688d0abe55c52a66afed790).
The inputs live in the ignored `.work/` directory and are checked against
[SHA-256 digests](bench/fixtures.sha256). See the [Unicode terms](https://www.unicode.org/license.txt)
before redistributing those data. The [recorded results](bench/results) contain measurements.
