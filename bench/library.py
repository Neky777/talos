"""Compare the embeddable library with an identical C host, including training through the same ABI."""
import argparse
import hashlib
import json
import runpy
import shutil
import statistics
import subprocess
import tempfile
from pathlib import Path

from compare import VERSION, PREVIOUS, ROOT, COMPILER, CLDR, run, read, cases, fixtures, compiler_digest

PASSES = {'v0.3': PREVIOUS, 'talos': []}


def libraries(source, pkg, training):
    paths = {}
    expected = None
    for label in ('release', *PASSES):
        out = ROOT / 'build/native' / label
        out.mkdir(exist_ok=True, parents=True)
        header, lib = out / 'ichor.h', out / 'libichor.a'
        flags = ['--emit', 'staticlib', '--emit-header', header, '-o', lib]
        if label == 'release':
            run([COMPILER, 'build', 'ichor', '--release', *flags], cwd=pkg)
            expected = header.read_bytes()
        else:
            extra = list(PASSES[label])
            extra += ['--harness', ROOT / 'bench/feed.c', *training]
            run([ROOT / 'talos', 'build', pkg, '--entry', 'ichor', *flags, *extra])
        if header.read_bytes() != expected:
            raise RuntimeError('C header differs')
        for name, test in [('check', source / 'tests/native.c'), ('feed', ROOT / 'bench/feed.c')]:
            run(['clang', '-O3', '-Wall', '-Wextra', '-I', out, test, lib, '-o', out / name])
        run([out / 'check'])
        paths[label] = out / 'feed'
    return paths


def measure(paths, data, count):
    times = {k: [] for k in paths}
    order = list(paths)
    expected = None
    with tempfile.TemporaryFile() as src:
        src.write(data)
        for i in range(count + 1):
            for name in order:
                src.seek(0)
                proc = subprocess.run([paths[name]], stdin=src, capture_output=True, check=True, timeout=60)
                if expected is None:
                    expected = proc.stdout
                if proc.stdout != expected:
                    raise RuntimeError(f'Retained grid mismatch for {name}')
                if i:
                    times[name].append(int(proc.stderr) / 1e6)
            order = order[1:] + order[:1]
    med = {k: statistics.median(v) for k, v in times.items()}
    return dict(samples_ms=times, median_ms=med, bytes=len(data),
                input_sha256=hashlib.sha256(data).hexdigest(),
                grid_sha256=hashlib.sha256(expected).hexdigest(), speedup=med['release'] / med['talos'])


def build_hosts(source, workloads):
    with tempfile.TemporaryDirectory() as d:
        pkg = Path(d)
        for file in source.glob('*.blood'):
            shutil.copyfile(file, pkg / file.name)
        training = []
        for name, data, *_ in workloads(12000):
            if name == 'agent':
                continue
            path = pkg / (name + '.bin')
            path.write_bytes(data)
            training.append(f'--train={path}')
        return libraries(source, pkg, training)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('ichor', type=Path)
    p.add_argument('--runs', type=int, default=11)
    p.add_argument('--repeat', type=Path, help='reuse the binaries measured in this report')
    p.add_argument('--output', type=Path, default=ROOT / 'build/library.json')
    args = p.parse_args()
    source = args.ichor.resolve()
    if not 1 <= args.runs <= 100 or (args.repeat and args.repeat.resolve() == args.output.resolve()):
        p.error('Use 1 to 100 runs and a separate output file')
    if read(['git', '-C', source, 'status', '--porcelain', '--', '*.blood', 'scripts/bench.py', 'tests/native.c']):
        p.error('Use a clean ICHOR source tree')
    fixtures()
    revision = read(['git', '-C', source, 'rev-parse', 'HEAD'])
    digest = compiler_digest()
    workloads = runpy.run_path(str(source / 'scripts/bench.py'))['workloads']
    old = json.loads(args.repeat.read_text()) if args.repeat else None
    if old is None:
        paths = build_hosts(source, workloads)
    else:
        paths = {k: ROOT / 'build/native' / k / 'feed' for k in ('release', *PASSES)}
    report = dict(talos=VERSION, compiler_sha256=digest, passes=PASSES, cldr=CLDR, ichor=revision,
                  blood=read([COMPILER, '--version']), cpu=read(['sysctl', '-n', 'machdep.cpu.brand_string']),
                  hosts={k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in paths.items()},
                  archives={k: hashlib.sha256((p.parent / 'libichor.a').read_bytes()).hexdigest()
                            for k, p in paths.items()},
                  header=hashlib.sha256((paths['release'].parent / 'ichor.h').read_bytes()).hexdigest())
    if old is not None and any(old[k] != v for k, v in report.items()):
        p.error('Build or environment changed since the first measurement')
    results = {}
    print(f'{"case":12}', *(f'{name:>11}' for name in paths))
    for case, data in cases('ichor', workloads):
        result = results[case] = measure(paths, data, args.runs)
        if old is not None and any(result[k] != old['cases'][case][k] for k in ('input_sha256', 'grid_sha256')):
            raise RuntimeError(f'Input or grid changed for {case}')
        print(f'{case:12}', *(f'{v:11.2f}' for v in result['median_ms'].values()),
              f"  {result['speedup']:.2f}x", flush=True)
    report.update(warmups=1, runs=args.runs, cases=results)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
