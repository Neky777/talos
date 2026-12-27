"""Repeat CLI timings without rebuilding and compare the Mach-O code sections."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import subprocess

from compare import ROOT, cases, measure
from compiler.driver import llvm_tools


def machine_code(tool, executable):
    lines = subprocess.check_output([tool, '-s', '--section=__text', executable]).splitlines()
    marker = b'Contents of section __TEXT,__text:'
    if marker not in lines or lines[-1] == marker:
        raise RuntimeError(f'Missing Mach-O code section in {executable}')
    return lines[lines.index(marker) + 1:]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ichor', required=True, type=Path)
    parser.add_argument('--baseline', type=Path, default=ROOT / 'build/results.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'build/recheck.json')
    parser.add_argument('--runs', type=int, default=21)
    opts = parser.parse_args()
    if not 1 <= opts.runs <= 100 or opts.baseline.resolve() == opts.output.resolve():
        parser.error('Use 1 to 100 runs and a separate output file')
    workloads = runpy.run_path(str(opts.ichor / 'scripts/bench.py'))['workloads']
    data = json.loads(opts.baseline.read_text())
    data['runs'] = opts.runs
    prev = next(k for k in ('v0.3', 'v0.2', 'v0.1') if k in data['passes'])
    data['note'] = f'Repeat measurements of the same executables. Only release, {prev} and talos were timed.'
    tool = llvm_tools() / 'llvm-objdump'
    for app in ('bwc', 'ichor', 'ascii'):
        entry = data['applications'].get(app)
        if not entry:
            continue
        paths = {k: ROOT / 'build' / f'{app}-bench' / k for k in ('release', prev, 'talos')}
        sizes = {k: path.stat().st_size for k, path in paths.items()}
        if any(size != entry['sizes'][k] for k, size in sizes.items()):
            raise RuntimeError(f'{app} executable size changed since the first run')
        entry['sizes'] = sizes
        digests = {k: hashlib.sha256(path.read_bytes()).hexdigest() for k, path in paths.items()}
        if 'sha256' in entry and any(digest != entry['sha256'][k] for k, digest in digests.items()):
            raise RuntimeError(f'{app} binary changed since the first run')
        entry['sha256'] = digests
        entry['identical_text_section'] = (
            machine_code(tool, paths[prev]) == machine_code(tool, paths['talos']))
        for name, payload in cases(app, workloads):
            result = measure(paths, entry['args'], payload, opts.runs)
            old = entry['cases'][name]
            if any(result[k] != old[k] for k in ('input_sha256', 'output_sha256')):
                raise RuntimeError(f'{app} {name} input or output changed since the first run')
            entry['cases'][name] = result
            print(app, name, result['median_ms'], flush=True)
    opts.output.write_text(json.dumps(data, indent=2) + '\n')


if __name__ == '__main__':
    main()
