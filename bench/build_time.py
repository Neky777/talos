"""Measure unprofiled ICHOR library builds and verify the outputs outside the timer."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import tempfile
import time


def digest(paths):
    result = hashlib.sha256()
    for path in paths:
        result.update(path.name.encode() + b'\0' + path.read_bytes() + b'\0')
    return result.hexdigest()


def measure(source, reference, root, *, compare_codegen=False):
    drivers = {'baseline': reference.resolve(), 'current': Path(__file__).resolve().parents[1]}
    if drivers['baseline'].samefile(drivers['current']):
        raise ValueError('Use a separate baseline checkout')
    package = root / 'ichor'
    package.mkdir()
    for path in source.glob('*.blood'):
        shutil.copyfile(path, package / path.name)
    if not (package / 'package.blood').is_file():
        raise ValueError('Expected the root of an ICHOR checkout')
    inputs = digest(sorted(package.glob('*.blood')))
    compilers = {label: digest([repo / 'talos', *sorted((repo / 'compiler').glob('*.py'))])
                 for label, repo in drivers.items()}
    order = ['baseline', 'current', 'current', 'baseline'] * 2
    seconds = {label: [] for label in drivers}
    expected = {}
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
    for i, label in enumerate(order):
        dest = root / str(i)
        dest.mkdir()
        header, lib = dest / 'ichor.h', dest / 'libichor.a'
        command = [drivers[label] / 'talos', 'build', package, '--emit', 'staticlib',
                   '--entry', 'ichor', '--emit-header', header, '-o', lib]
        start = time.perf_counter_ns()
        subprocess.run(command, env=env, stdout=subprocess.DEVNULL, check=True)
        seconds[label].append((time.perf_counter_ns() - start) / 1e9)
        outputs = {path.name: path.read_bytes() for path in (header, lib)}
        key = label if compare_codegen else 'both'
        if outputs != expected.setdefault(key, outputs):
            raise RuntimeError(f'Archive or ABI header differed in build {i + 1} ({label})')
    if compare_codegen:
        if expected['baseline']['ichor.h'] != expected['current']['ichor.h']:
            raise RuntimeError('The two builds expose different C headers')
        # Each revision is byte-stable. Exercise both distinct libraries
        # via the same public ABI after all eight timed builds.
        for label in drivers:
            folder = root / str(order.index(label))
            probe = folder / 'native'
            subprocess.run(['clang', '-O2', '-I', folder, source / 'tests/native.c',
                            folder / 'libichor.a', '-o', probe], check=True)
            subprocess.run([probe], check=True, stdout=subprocess.DEVNULL)
    hashes = {key: {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
              for key, files in expected.items()}
    return dict(blood_sources_sha256=inputs, compiler_sha256=compilers, order=order,
                seconds=seconds, median_seconds={k: statistics.median(v) for k, v in seconds.items()},
                output_sha256=hashes if compare_codegen else hashes['both'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ichor', type=Path)
    parser.add_argument('baseline', type=Path, help='Trusted baseline TALOS checkout')
    parser.add_argument('--compare-codegen', action='store_true',
                        help='Allow different machine code between revisions, require stable repeats, '
                             'identical headers and native tests for both archives')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        print(json.dumps(measure(args.ichor, args.baseline, Path(work),
                                 compare_codegen=args.compare_codegen), indent=2))
