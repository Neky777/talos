"""Time ICHOR's own foreground-echo benchmark with up to 100 disposable PTYs."""
import argparse
import json
from pathlib import Path
import statistics
import tempfile

from compare import ROOT, VERSION, read, run
from ichor_rc import BUILD, VARIANTS, verify_files


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('ichor', type=Path)
    p.add_argument('--runs', type=int, default=3)
    p.add_argument('--sessions', type=int, choices=range(1, 101), metavar='N',
                   help='repeat one concurrency level instead of 1, 50 and 100')
    p.add_argument('--paced', action='store_true', help='offer a fixed rate per background PTY')
    p.add_argument('--output', type=Path, default=BUILD / 'pressure.json')
    args = p.parse_args()
    source = args.ichor.resolve()
    if not 1 <= args.runs <= 30:
        p.error('Use 1 to 30 runs')
    measured = json.loads((BUILD / 'library.json').read_text())
    revision = read(['git', '-C', source, 'rev-parse', 'HEAD'])
    if (revision != measured['ichor'] or VERSION != measured['talos'] or
            read(['git', '-C', source, 'status', '--porcelain', '--', 'benchmarks/load.c'])):
        p.error('Use the same unmodified benchmark revision as the library')
    report = dict(ichor=revision, talos=VERSION, blood=measured['blood'], cpu=measured['cpu'],
                  archives=measured['archives'], runs=args.runs, paced=args.paced, sessions={})
    flags = ['--paced'] if args.paced else []
    with tempfile.TemporaryDirectory() as d:
        hosts = {}
        for name in VARIANTS:
            folder = BUILD / 'native' / name
            lib, header = folder / 'libichor.a', folder / 'ichor.h'
            verify_files({'archive': lib, 'header': header},
                         {'archive': measured['archives'][name], 'header': measured['header']})
            hosts[name] = Path(d) / name
            run(['clang', '-std=gnu11', '-O3', '-Wall', '-Wextra', '-pthread', '-I', folder,
                 source / 'benchmarks/load.c', lib, '-lutil', '-o', hosts[name]])
        for count in ([args.sessions] if args.sessions else [1, 50, 100]):
            rows = report['sessions'][count] = {name: [] for name in hosts}
            order = list(hosts)
            for _ in range(args.runs):
                for name in order:
                    result = run([hosts[name], str(count), *flags], capture_output=True, timeout=30)
                    sample = json.loads(result.stdout)
                    if (sample['keys_verified'] != sample['samples'] or not sample['samples'] or
                            sample['sessions'] != count or (count > 1 and not sample['background_bytes'])):
                        raise RuntimeError(f'Incomplete PTY run for {name}')
                    rows[name].append(sample)
                order = order[1:] + order[:1]
            for name, samples in rows.items():
                p95 = statistics.median(s['p95_ms'] for s in samples)
                rate = statistics.median(s['background_MB_s'] for s in samples)
                print(f'{count:3} PTYs {name:8} echo p95 {p95:.4f} ms, background {rate:.2f} MB/s', flush=True)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
