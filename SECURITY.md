# Reporting a security issue in TALOS

Please keep sensitive details out of public issues, pull requests and
discussions. Select **Security → Report a vulnerability** on the
[GitHub repository](https://github.com/Neky777/talos/security)
when the button is available. If it is missing, open an issue asking
@Neky777 to enable private reporting. Leave all technical details out
of that request.

In the private report, include the commit, platform, affected component,
observed impact and the smallest synthetic example that reproduces it.
Use a minimal Blood package and list compiler versions and flags.
Remove proprietary source, real training inputs, local paths and
credentials. Note whether the problem affects compilation, profiling
or the generated program.

## Trust boundaries

Build only trusted inputs. Profiling with `--train` executes the compiled
program with your permissions. The tests and benchmarks also run native
code. Use synthetic inputs in an isolated working directory.
