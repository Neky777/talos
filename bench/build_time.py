"""Measure unprofiled ICHOR library builds, checking every byte of both outputs."""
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


def measure(source, reference, root):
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
    expected = None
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
        if expected is None:
            expected = outputs
        if outputs != expected:
            raise RuntimeError(f'Archive or ABI header differed in build {i + 1} ({label})')
    return dict(blood_sources_sha256=inputs, compiler_sha256=compilers, order=order,
                seconds=seconds, median_seconds={k: statistics.median(v) for k, v in seconds.items()},
                output_sha256={k: hashlib.sha256(v).hexdigest() for k, v in expected.items()})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ichor', type=Path)
    parser.add_argument('baseline', type=Path, help='Trusted baseline TALOS checkout')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        print(json.dumps(measure(args.ichor, args.baseline, Path(work)), indent=2))
