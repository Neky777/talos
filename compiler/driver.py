"""TALOS native compiler. Blood owns language checks and ABI."""
import argparse
import os
import math
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

from . import flow, loops, specialize, stack, text
from .tables import rewrite_units as rewrite_tables
from .units import edit

VERSION = '0.5.0'


def run(argv, **kwargs):
    return subprocess.run(argv, check=True, **kwargs)


def read(argv):
    return run(argv, text=True, stdout=subprocess.PIPE).stdout.strip()


def blood_path():
    local = Path(__file__).resolve().parents[1] / '.work/toolchain/blood'
    return os.environ.get('BLOOD') or (str(local) if local.is_file() else 'blood')


def llvm_tools():
    if os.environ.get('TALOS_LLVM_BIN'):
        return Path(os.environ['TALOS_LLVM_BIN'])
    if shutil.which('llvm-link') and shutil.which('opt'):
        return Path(shutil.which('llvm-link')).parent
    if shutil.which('rustc'):
        host = next(s[6:] for s in read(['rustc', '-vV']).splitlines() if s.startswith('host: '))
        path = Path(read(['rustc', '--print', 'sysroot'])) / 'lib/rustlib' / host / 'bin'
        if (path / 'llvm-link').exists():
            return path
    raise ValueError('Set TALOS_LLVM_BIN to a directory with llvm-link and opt.')


def manifest(root):
    text = (root / 'MANIFEST.txt').read_text()
    if not text.startswith('schema: b2.seed.ir.v1\n') or 'native-src: ' in text:
        raise ValueError('Expected a pure Blood executable (b2.seed.ir.v1, no native sources)')
    flags = shlex.split(next((s[8:] for s in text.splitlines() if s.startswith('cflags: ')), ''))
    if not flags:
        raise ValueError('Missing C flags in Blood manifest')
    shards = sorted(root.glob('*.ll'))
    if not shards or any(f.name not in text for f in shards):
        raise ValueError('Invalid Blood IR bundle')
    return shards, flags


def native(shards, flags, out, jobs, profile=()):
    clang = os.environ.get('CLANG', 'clang')
    shared = ['-flto=full', *profile]
    target = [f for f in flags if f.startswith('--target=')]
    objects = [p.with_suffix('.o') for p in shards]

    def compile_unit(pair):
        src, obj = pair
        run([clang, *flags, *shared, '-c', src, '-o', obj])

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(compile_unit, zip(shards, objects)))
    dead = ['-Wl,-dead_strip'] if sys.platform == 'darwin' else []
    run([clang, *target, '-O3', *shared, *dead, *objects, '-lm', '-o', out])


def lower(ssa, units):
    tables = rewrite_tables(ssa, units)
    for name, size in tables.items():
        print(f'  table  {size:6} B  {name.split("$")[1]}', flush=True)
    print(f'TALOS: {len(tables)} classifiers lowered', flush=True)


def lower_file(path):
    with edit([path]) as units:
        lower(units[path], units)


def lower_loops(units):
    changes = loops.rewrite_units(units)
    for name, kind, bits in changes:
        print(f'  loop   {kind:>6} i{bits}  {name}', flush=True)
    print(f'TALOS: {len(changes)} loops versioned', flush=True)


def optimize_shards(args, shards, ssa=None):
    if ssa is None and args.no_loops and args.no_text and args.no_stack and args.no_specialize and args.no_flow:
        return
    with edit(shards) as units:
        if ssa is not None:
            lower(ssa, units)
        optimize_units(args, units)


def optimize_units(args, units):
    if not args.no_loops:
        lower_loops(units)
    for path in (() if args.no_text and args.no_stack else units):
        new = units[path]
        if not args.no_text:
            new, prefixes = text.rewrite(new, probe=not args.no_flow)
            for fn, lanes in prefixes:
                print(f'  text   {lanes:2} lanes  {fn}', flush=True)
        if not args.no_stack:
            new, promotions = stack.rewrite(new)
            for fn, size in promotions:
                print(f'  stack  {size:5} B  {fn}', flush=True)
        units[path] = new
    if not args.no_specialize:
        for fn, arg, val, sites in specialize.rewrite_units(units):
            print(f'  specialize  {fn}  arg{arg}={val} ({sites} sites)', flush=True)
    if not args.no_flow:
        for fn, guards, calls in flow.rewrite_units(units):
            print(f'  flow   {guards} guards, {calls} direct callees  {fn}', flush=True)


def collect(args, package, root, train, tool):
    inputs = []
    for i, path in enumerate(args.train):
        env = dict(os.environ, LLVM_PROFILE_FILE=str(root / f'run-{i}-%m.profraw'))
        with path.open('rb') as src, tempfile.TemporaryFile() as log:
            try:
                run([train, *args.arg], stdin=src, stdout=subprocess.DEVNULL,
                    stderr=log, env=env, cwd=package, timeout=args.timeout)
            except subprocess.CalledProcessError:
                log.seek(0)
                sys.stderr.buffer.write(log.read(4096))
                raise
        profiles = sorted(root.glob(f'run-{i}-*.profraw'))
        if not profiles:
            raise ValueError(f'Profile missing after training on {path}')
        # Merge counters, not extra training runs. Keep every module emitted
        # by this input and exclude unrelated profiles from the directory.
        weight = args.train_weight[i] if args.train_weight else 1
        for profile in profiles:
            inputs.append(profile if weight == 1 else f'--weighted-input={weight},{profile}')
    profdata = root / 'pgo.profdata'
    run([tool, 'merge', '-o', profdata, *inputs])
    return profdata


def profiler_runtime(llvm):
    # The host Clang runtime can use a different raw counter format.
    if os.environ.get('TALOS_PROFILE_RT'):
        return Path(os.environ['TALOS_PROFILE_RT']).resolve(strict=True)
    runtimes = list((llvm.parent / 'lib').glob('libprofiler_builtins-*.rlib'))
    if len(runtimes) != 1:
        raise ValueError('Set TALOS_PROFILE_RT to the profile runtime matching TALOS_LLVM_BIN')
    return runtimes[0]


def library(args, root, package, output):
    """Link the upstream unoptimized LTO archive before analysis and codegen."""
    if not args.entry:
        raise ValueError('staticlib needs --entry NAMESPACE')
    if args.train and not (args.harness and args.emit_header):
        raise ValueError('staticlib training requires --harness and --emit-header')
    llvm = llvm_tools()
    header = args.emit_header
    flags = []
    if header:
        if header.suffix != '.h' or header.is_symlink() or header.resolve() == output.resolve():
            raise ValueError('Expected a separate .h file')
        generated = root / header.name
        flags = ['--emit-header', generated]
    run([args.blood, 'build', args.entry, '--release', '--emit', 'staticlib',
         '--opt', '0', '--lto', 'full', *flags, '-o', root / 'input.a'], cwd=package)
    rewrite = not (args.no_loops and args.no_text and args.no_stack and args.no_specialize and args.no_flow)
    # The passes edit textual IR. Ask the linker to emit it directly.
    linked = root / ('linked.ll' if rewrite else 'linked.bc')
    output_format = ['-S'] if rewrite else []
    run([llvm / 'llvm-link', *output_format, root / 'input.a', '-o', linked])
    if rewrite:
        optimize_shards(args, [linked])
    ir = root / 'library.ll'
    run([llvm / 'opt', '-passes=verify,function(sroa,early-cse)', '-S', linked, '-o', ir])
    if not args.no_tables:
        lower_file(ir)

    def codegen(name, flags):
        bc, obj = root / (name + '.bc'), root / (name + '.o')
        run([llvm / 'opt', '-passes=verify,default<O3>,verify', *flags, ir, '-o', bc])
        run([llvm / 'llc', '-O3', '-filetype=obj', '-relocation-model=pic', bc, '-o', obj])
        return obj

    profile = []
    if args.train:
        runtime = profiler_runtime(llvm)
        instrumented = codegen('instrumented', ['-pgo-kind=pgo-instr-gen-pipeline'])
        train = root / 'train'
        run([os.environ.get('CLANG', 'clang'), '-O2', '-I', root, args.harness.resolve(),
             instrumented, runtime, '-o', train])
        profdata = collect(args, package, root, train, llvm / 'llvm-profdata')
        profile = ['-pgo-kind=pgo-instr-use-pipeline', f'-profile-file={profdata}']
    obj = codegen('talos', profile)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix='.talos-') as stage:
        archive = Path(stage) / 'library.a'
        run([llvm / 'llvm-ar', 'rcs', archive, obj])
        if header:
            header.parent.mkdir(exist_ok=True, parents=True)
            with tempfile.TemporaryDirectory(dir=header.parent, prefix='.talos-') as tmp:
                staged = Path(tmp) / header.name
                shutil.copyfile(generated, staged)
                os.replace(staged, header)
        os.replace(archive, output)
    print(f'TALOS: built {output}')


def build(args):
    package = args.package.resolve(strict=True)
    output = args.output.absolute()
    if output.is_symlink() or (output.exists() and not output.is_file()):
        raise ValueError(f'Invalid output: {output}')
    if args.emit == 'staticlib':
        if output.suffix != '.a':
            raise ValueError('Expected an archive output with the .a extension')
    elif args.entry or args.emit_header or args.harness:
        raise ValueError('--entry, --harness and --emit-header require --emit staticlib')
    elif output.suffix == '.blood' or (output.exists() and not os.access(output, os.X_OK)):
        raise ValueError(f'Output is not an executable: {output}')
    if not package.is_dir() or not (package / 'package.blood').is_file():
        raise ValueError('Expected a package directory containing package.blood')
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        raise ValueError('Training timeout must be positive')
    if args.jobs < 1 or args.jobs > 64:
        raise ValueError('Choose 1 to 64 parallel workers')
    if args.harness and not args.harness.is_file():
        raise ValueError('Expected a C harness file')
    if args.harness and not args.train:
        raise ValueError('--harness requires --train')
    if args.arg and not args.train:
        raise ValueError('--arg is for --train')
    if args.train_weight:
        if len(args.train_weight) != len(args.train):
            raise ValueError('Supply one --train-weight per --train input, in order')
        if any(not 1 <= w <= 1000 for w in args.train_weight):
            raise ValueError('--train-weight must be between 1 and 1000')
    if any(not path.is_file() for path in args.train):
        raise ValueError('Each --train must be a regular input file')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='talos-') as tmp:
        root = Path(tmp)
        if args.emit == 'staticlib':
            return library(args, root, package, output)
        ir = root / 'ir'
        run([args.blood, 'build', '--release', '--emit', 'ir', '-o', ir], cwd=package)
        shards, flags = manifest(ir)
        ssa = None
        if not args.no_tables:
            llvm = llvm_tools()
            run([llvm / 'llvm-link', *shards, '-o', root / 'all.bc'])
            ssa = read([llvm / 'opt', '-passes=function(sroa,early-cse)', '-S',
                        root / 'all.bc', '-o', '-'])
        optimize_shards(args, shards, ssa)
        profile = []
        if args.train:
            print(f'TALOS: profiling {len(args.train)} inputs', flush=True)
            train = root / 'train'
            native(shards, flags, train, args.jobs, ['-fprofile-generate'])
            tool = os.environ.get('LLVM_PROFDATA') or (read(['xcrun', '-find', 'llvm-profdata'])
                                                       if sys.platform == 'darwin' else 'llvm-profdata')
            profdata = collect(args, package, root, train, tool)
            profile = [f'-fprofile-use={profdata}', '-Werror=profile-instr-out-of-date']
        # Link into a fresh directory on the same filesystem. A failed build
        # or training run never replaces the last executable.
        with tempfile.TemporaryDirectory(dir=output.parent, prefix='.talos-') as staging:
            exe = Path(staging) / output.name
            native(shards, flags, exe, args.jobs, profile)
            os.replace(exe, output)
    print(f'TALOS: built {output}')


def main():
    parser = argparse.ArgumentParser(prog='talos', description='Blood in. Machine code out.')
    parser.add_argument('--version', action='version', version=f'TALOS {VERSION}')
    build_cmd = parser.add_subparsers(required=True).add_parser('build', help='compile a Blood package')
    build_cmd.add_argument('package', type=Path, nargs='?', default=Path.cwd())
    build_cmd.add_argument('-o', '--output', type=Path, required=True)
    build_cmd.add_argument('--emit', choices=['exe', 'staticlib'], default='exe')
    build_cmd.add_argument('--entry', help='Blood namespace to export as a static library')
    build_cmd.add_argument('--emit-header', type=Path, help='static library C header path')
    build_cmd.add_argument('--harness', type=Path, help='C main for training a static library')
    build_cmd.add_argument('--blood', default=blood_path())
    build_cmd.add_argument('-j', '--jobs', type=int, default=min(6, os.cpu_count() or 1))
    build_cmd.add_argument('--train', type=Path, action='append', default=[], metavar='FILE',
                           help='run the instrumented program with FILE on stdin, repeatable')
    build_cmd.add_argument('--train-weight', type=int, action='append', default=[], metavar='N',
                           help='relative profile count (1..1000), one per --train in order')
    build_cmd.add_argument('--arg', action='append', default=[], help='training program argument')
    build_cmd.add_argument('--timeout', type=float, default=60, help='seconds per training input')
    build_cmd.add_argument('--no-loops', action='store_true', help='disable bulk vector copy, map, fill and shift')
    build_cmd.add_argument('--no-text', action='store_true', help='disable vectorized byte prefixes')
    build_cmd.add_argument('--no-stack', action='store_true', help='disable stack promotion of local vectors')
    build_cmd.add_argument('--no-specialize', action='store_true', help='disable literal argument specialization')
    build_cmd.add_argument('--no-flow', action='store_true', help='disable interprocedural buffer analysis')
    build_cmd.add_argument('--no-tables', action='store_true', help='skip classifier lowering for comparison')
    args = parser.parse_args()
    if '/' in args.blood:
        args.blood = os.path.abspath(args.blood)
    try:
        build(args)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f'TALOS: {error}\n')
