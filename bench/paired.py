"""Compare two packaged TALOS libraries on the same ICHOR commit."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import statistics
import tempfile

from compare import CLDR, ROOT, cases, fixtures, read, run
from library import measure


def verify(folder, revision):
    expected = {}
    for line in (folder / 'SHA256SUMS').read_text().splitlines():
        digest, name = line.split('  ', 1)
        expected[name] = digest
    for name in ('manifest.json', 'ichor.h', 'libichor.a'):
        if hashlib.sha256((folder / name).read_bytes()).hexdigest() != expected[name]:
            raise ValueError(f'Mismatched {folder / name}')
    manifest = json.loads((folder / 'manifest.json').read_bytes())
    if manifest['ichor'] != revision:
        raise ValueError('Use the same ICHOR commit for both libraries and workloads')
    return dict(talos=manifest['talos'], compiler_sha256=manifest['compiler_sha256'],
                blood=manifest['blood'], header=expected['ichor.h'], archive=expected['libichor.a'])


def workloads(bench):
    yield from cases('ichor', bench['workloads'])
    for group in ('region_workloads', 'edit_workloads'):
        for name, data, *_ in bench[group](100000):
            yield name, data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('ichor', 'baseline', 'candidate'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--runs', type=int, default=20)
    args = parser.parse_args()
    if args.runs < 2 or args.runs % 2:
        parser.error('Use a positive even number of runs to balance order')
    fixtures()
    source = args.ichor.resolve()
    if read(['git', '-C', source, 'status', '--porcelain']):
        parser.error('Use a clean ICHOR tree')
    revision = read(['git', '-C', source, 'rev-parse', 'HEAD'])
    folders = (args.baseline.resolve(), args.candidate.resolve())
    a, b = (verify(folder, revision) for folder in folders)
    if a['header'] != b['header'] or a['blood'] != b['blood']:
        parser.error('Expected identical C headers and Blood versions')
    bench = runpy.run_path(str(source / 'scripts/bench.py'))
    results = {}
    with tempfile.TemporaryDirectory() as tmp:
        paths = {}
        # Use library.measure's two internal labels only inside this loop.
        for label, folder in zip(('release', 'talos'), folders):
            paths[label] = Path(tmp) / label
            run(['clang', '-O3', '-I', folder, ROOT / 'bench/feed.c',
                 folder / 'libichor.a', '-o', paths[label]])
        for name, data in workloads(bench):
            row = measure(paths, data, args.runs)
            for key in ('samples_ms', 'median_ms'):
                row[key] = dict(baseline=row[key]['release'], candidate=row[key]['talos'])
            results[name] = row
    ratio = statistics.geometric_mean(r['speedup'] for r in results.values())
    print(json.dumps(dict(ichor=revision, cldr=CLDR, cpu=read(['sysctl', '-n', 'machdep.cpu.brand_string']),
                          baseline=a, candidate=b, warmups=1, runs=args.runs,
                          geomean=ratio, cases=results), indent=2))


if __name__ == '__main__':
    main()
