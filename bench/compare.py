"""Rebuild and time executables end-to-end. Run from the TALOS checkout."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import runpy
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

from fetch import ROOT, BLOOD, CLDR, fixtures

sys.path.insert(0, str(ROOT))
from compiler.driver import VERSION, blood_path, read, run

COMPILER = str(Path(blood_path()).resolve()) if '/' in blood_path() else blood_path()
CLI = ['--cols', '120', '--rows', '32', '--history', '1200', '--json']
PREVIOUS = ['--no-flow']
PASSES = {'control': ['--no-loops', '--no-tables', '--no-text', '--no-stack', '--no-specialize', *PREVIOUS],
          'v0.3': PREVIOUS, 'talos': []}
VARIANTS = ['release', 'blood-pgo', *PASSES]
ENV = dict(os.environ, LC_ALL='en_US.UTF-8')


def compiler_digest():
    digest = hashlib.sha256()
    for path in [ROOT / 'talos', *sorted((ROOT / 'compiler').glob('*.py'))]:
        digest.update(path.name.encode() + b'\0' + path.read_bytes() + b'\0')
    return digest.hexdigest()


def build_all(work, pkg, train, args):
    work.mkdir(parents=True, exist_ok=True)
    output = {key: work / key for key in VARIANTS}
    base = [COMPILER, 'build', '--release']
    run([*base, '-o', output['release']], cwd=pkg)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        p = Path(tmp)
        inputs = []
        for name, data in train.items():
            path = p / name
            path.write_bytes(data)
            inputs.append(path)
        opts = ['--opt', '3', '--lto', 'full', '--pgo']
        instrumented = p / 'instrumented'
        run([*base, *opts, f'generate={p}/raw', '-o', instrumented], cwd=pkg)
        for path in inputs:
            with path.open('rb') as src:
                run([instrumented, *args], stdin=src, stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE, cwd=pkg, timeout=60)
        raw = sorted((p / 'raw').glob('*.profraw'))
        if not raw:
            raise RuntimeError('Blood did not write a profile')
        profdata = read(['xcrun', '-find', 'llvm-profdata'])
        run([profdata, 'merge', '-o', p / 'merged', *raw])
        run([*base, *opts, f'use={p}/merged', '-o', output['blood-pgo']], cwd=pkg)
        for variant, flags in PASSES.items():
            run([ROOT / 'talos', 'build', pkg, '--blood', COMPILER, *flags, '-o', output[variant],
                 *[f'--train={path}' for path in inputs], *[f'--arg={a}' for a in args]])
    return output


def cldr(locales):
    rows = []
    for code in locales.split():
        doc = json.loads((ROOT / f'.work/cldr/{code}.json').read_text())
        names = doc['main'][code]['localeDisplayNames']['languages']
        rows.extend(name + '\r\n' for name in names.values())
    block = ''.join(rows).encode()
    return block * (8 * 1024 * 1024 // len(block) + 1)


def measure(exes, args, data, count):
    expected = None
    times = {k: [] for k in exes}
    order = list(exes)
    with tempfile.TemporaryFile() as source:
        source.write(data)
        for i in range(count + 1):
            for label in order:
                source.seek(0)
                start = time.perf_counter_ns()
                proc = run([exes[label], *args], stdin=source, capture_output=True, timeout=60)
                elapsed = (time.perf_counter_ns() - start) / 1e6
                if expected is None:
                    expected = proc.stdout
                    if not expected:
                        raise RuntimeError('Unexpected empty output')
                if proc.stdout != expected or proc.stderr:
                    raise RuntimeError(f'Output mismatch: {exes[label]}')
                if i:
                    times[label].append(elapsed)
            order = order[1:] + order[:1]
    med = {k: statistics.median(v) for k, v in times.items()}
    return {'bytes': len(data), 'input_sha256': hashlib.sha256(data).hexdigest(),
            'output_sha256': hashlib.sha256(expected).hexdigest(), 'samples_ms': times,
            'median_ms': med, 'speedup': med['release'] / med['talos']}


def cases(app, workloads):
    for name, data, *_ in workloads(100000):
        if app == 'ichor' or name in ('scroll', 'agent'):
            yield name, data
    if app == 'ascii':
        # A held-out source tree, with the original line breaks. Repeat it
        # to keep process startup small relative to the scan.
        source = b'\n'.join(p.read_bytes() for p in sorted((ROOT / '.work/bwc').rglob('*.blood')))
        yield 'source', source * (16 * 1024 * 1024 // len(source) + 1)
        yield 'binary', bytes(range(256)) * 65536
    if app == 'ichor':
        # Hold these streams out of training. DCH and ICH move overlapping
        # cells left and right. ECH paints an interior span of the row.
        line = b'\r' + b'0123456789' * 11
        yield 'delete', (line + b'\x1b[3G\x1b[5P\x1b[19G\x1b[3P') * 100000
        yield 'insert', (line + b'\x1b[3G\x1b[5@\x1b[19G\x1b[3@') * 100000
        yield 'erase', (line + b'\x1b[6G\x1b[91X') * 100000
    for name, languages in [('cldr-10', 'en ru ja hi ar bn ta th he zh'),
                            ('cldr-en', 'en'), ('cldr-ru', 'ru'), ('cldr-hi', 'hi')]:
        yield name, cldr(languages)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--ichor', type=Path, required=True, help='trusted ICHOR checkout')
    p.add_argument('--runs', type=int, default=11)
    p.add_argument('--output', type=Path, default=ROOT / 'build/results.json')
    p.add_argument('--app', choices=['ichor', 'bwc', 'ascii', 'both', 'all'], default='all')
    opts = p.parse_args()
    if not 1 <= opts.runs <= 100:
        p.error('Expected 1 to 100 runs')
    fixtures()
    ichor = opts.ichor.resolve()
    workloads = runpy.run_path(str(ichor / 'scripts/bench.py'))['workloads']
    if read(['git', '-C', ichor, 'status', '--porcelain', '--', '*.blood', 'scripts/bench.py']):
        p.error('Use a clean ICHOR source tree')
    report = dict(talos=VERSION, compiler_sha256=compiler_digest(), passes=PASSES,
                  cpu=read(['sysctl', '-n', 'machdep.cpu.brand_string']), os=platform.platform(),
                  blood=read([COMPILER, '--version']), clang=read(['clang', '--version']).splitlines()[0],
                  ichor=read(['git', '-C', ichor, 'rev-parse', 'HEAD']), bwc=BLOOD, cldr=CLDR,
                  warmups=1, runs=opts.runs, applications={})
    train = {k: v for k, v, *_ in workloads(12000) if k != 'agent'}
    for name, source, args in [('ichor', ichor, CLI), ('bwc', ROOT / '.work/bwc', ['-lwcmL']),
                               ('ascii', ROOT / 'examples/ascii', [])]:
        if opts.app not in (name, 'all') and not (opts.app == 'both' and name != 'ascii'):
            continue
        with tempfile.TemporaryDirectory(prefix='talos-src-') as tmp:
            pkg = Path(tmp)
            for path in source.glob('*.blood'):
                shutil.copyfile(path, pkg / path.name)
            if name == 'bwc':
                shutil.copytree(source / 'count', pkg / 'count')
            exes = build_all(ROOT / 'build' / (name + '-bench'), pkg, train, args)
        result = report['applications'][name] = dict(
            args=args, cases={}, sizes={k: v.stat().st_size for k, v in exes.items()},
            sha256={k: hashlib.sha256(v.read_bytes()).hexdigest() for k, v in exes.items()})
        print(f'{name:14}', *(f'{key:>11}' for key in exes), '   speedup')
        for case, data in cases(name, workloads):
            metrics = measure(exes, args, data, opts.runs)
            result['cases'][case] = metrics
            print(f'{case:14}', *(f'{v:11.2f}' for v in metrics['median_ms'].values()),
                  f"  {metrics['speedup']:.2f}x", flush=True)
        opts.output.parent.mkdir(exist_ok=True, parents=True)
        opts.output.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
