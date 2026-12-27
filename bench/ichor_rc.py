"""Package and test the measured ICHOR builds in a disposable git snapshot."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile

from compare import COMPILER, ROOT, VERSION, compiler_digest, read, run

BUILD = ROOT / 'build'
VARIANTS = ('release', 'v0.3', 'talos')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_files(files, expected):
    for name, path in files.items():
        if sha(path) != expected[name]:
            raise RuntimeError(f'{path} differs from the measured file')


def artifacts(source, revision, cli_file, repeat_file):
    library, other, baseline, repeat = [json.loads(f.read_text()) for f in
                                        (BUILD / 'library.json', BUILD / 'library-repeat.json',
                                         cli_file, repeat_file)]
    digest = compiler_digest()
    for report in (library, other, baseline, repeat):
        if (report['ichor'] != revision or report['talos'] != VERSION or report['compiler_sha256'] != digest or
                report['blood'] != read([COMPILER, '--version']) or
                report['passes']['v0.3'] != ['--no-flow'] or report['passes']['talos']):
            raise RuntimeError('Rebuild benchmarks with this ICHOR revision and compiler')
    if any(library[k] != other[k] for k in ('archives', 'hosts', 'header')):
        raise RuntimeError('Library repeat used different binaries')
    pressure = json.loads((BUILD / 'pressure.json').read_text())
    if (pressure['ichor'] != revision or pressure['archives'] != library['archives'] or
            set(pressure['sessions']) != {'1', '50', '100'}):
        raise RuntimeError('Run the PTY benchmark on the measured libraries')
    if read(['git', '-C', source, 'status', '--porcelain']):
        raise RuntimeError('Use a clean ICHOR checkout')
    cli = baseline['applications']['ichor']
    check = repeat['applications']['ichor']
    if not cli['cases'] or any(set(cli['cases']) != set(r['cases']) for r in (check, library, other)):
        raise RuntimeError('Incomplete measurement set')
    for name, first in cli['cases'].items():
        second = check['cases'][name]
        if (first['input_sha256'] != library['cases'][name]['input_sha256'] or
                any(library['cases'][name][k] != other['cases'][name][k] for k in ('input_sha256', 'grid_sha256')) or
                any(first[k] != second[k] for k in ('input_sha256', 'output_sha256'))):
            raise RuntimeError(f'Input or output changed for {name}')
    result = {}
    for variant in VARIANTS:
        native = BUILD / 'native' / variant
        files = {'ichor': BUILD / 'ichor-bench' / variant,
                 'ichor.h': native / 'ichor.h', 'libichor.a': native / 'libichor.a'}
        hashes = {'ichor': cli['sha256'][variant], 'ichor.h': library['header'],
                  'libichor.a': library['archives'][variant]}
        if check['sha256'][variant] != hashes['ichor']:
            raise RuntimeError('Recheck used a different CLI')
        verify_files(files, hashes)
        result[variant] = files, hashes
    return result


def transcript(tmp, builds):
    expected = None
    exe = tmp / 'stream'
    for variant, (files, _) in builds.items():
        run(['clang', '-O2', '-Wall', '-Wextra', '-Werror', '-I', files['ichor.h'].parent,
             ROOT / 'tests/stream.c', files['libichor.a'], '-o', exe])
        trace = subprocess.check_output([exe], timeout=30)
        if expected is None:
            expected = trace
        if not trace or trace != expected:
            raise RuntimeError(f'Intermediate grid states differ for {variant}')
    print(f'PASS: {len(expected):,} matching bytes in streaming test', flush=True)
    return dict(bytes=len(expected), sha256=hashlib.sha256(expected).hexdigest())


def package(snapshot, dest, variant, build):
    files, hashes = build
    work = snapshot / 'build'
    work.mkdir(exist_ok=True)
    staged = {name: work / name for name in files}
    for name, path in files.items():
        shutil.copy2(path, staged[name])
    verify_files(staged, hashes)
    # Tell make to use the exact benchmark artifacts, independent of timestamps.
    make = ['make', '-o', 'build/ichor', '-o', 'build/libichor.a', f'BLOOD={COMPILER}']
    print(f'Checking {variant}...', flush=True)
    if variant == 'talos':
        run([*make, 'check', 'test', 'native-test', 'metal-check', 'app', 'app-check'],
            cwd=snapshot, timeout=300)
    else:
        run([*make, 'native-test', 'app', 'app-check'], cwd=snapshot, timeout=180)
    verify_files(staged, hashes)
    dest.mkdir()
    for name, path in staged.items():
        shutil.copy2(path, dest / name)
    app = dest / 'ICHOR.app'
    shutil.copytree(work / app.name, app, symlinks=True)
    run(['codesign', '--verify', '--strict', app])
    # Keep the CLI, library and header together with the same notices as the app.
    notices = app / 'Contents/Resources/Licenses'
    if notices.is_dir():
        shutil.copytree(notices, dest / 'Licenses')
    archive = dest / 'ICHOR-macOS-arm64.zip'
    run(['ditto', '-c', '-k', '--keepParent', app, archive])
    unpacked = snapshot / 'unpacked'
    run(['ditto', '-x', '-k', archive, unpacked])
    run(['codesign', '--verify', '--strict', unpacked / app.name])
    binary = Path('Contents/MacOS/ICHOR')
    if sha(unpacked / app.name / binary) != sha(app / binary):
        raise RuntimeError('Application changed during zip round trip')
    info = plistlib.loads((app / 'Contents/Info.plist').read_bytes())
    return dict(version=info['CFBundleShortVersionString'], build=info['CFBundleVersion'],
                macos_minimum=info['LSMinimumSystemVersion'], signature='ad hoc', sha256=sha(archive))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ichor', type=Path)
    parser.add_argument('--baseline', type=Path, default=BUILD / 'results.json')
    parser.add_argument('--repeat', type=Path, default=BUILD / 'recheck.json')
    parser.add_argument('--output', type=Path, default=BUILD / 'ichor-rc')
    args = parser.parse_args()
    source, dest = args.ichor.resolve(), args.output.absolute()
    if platform.system() != 'Darwin' or platform.machine() != 'arm64':
        parser.error('The application requires an Apple silicon Mac')
    if os.path.lexists(dest):
        parser.error(f'{dest} already exists. Use a new --output directory.')
    revision = read(['git', '-C', source, 'rev-parse', 'HEAD'])
    builds = artifacts(source, revision, args.baseline, args.repeat)
    # Build the complete tracked tree, including the app's artwork and license inputs.
    archive = subprocess.check_output(['git', '-C', source, 'archive', '--format=tar', revision])
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix='.ichor-rc-') as d:
        tmp = Path(d)
        out = tmp / 'out'
        manifest = dict(ichor=revision, talos=VERSION, compiler_sha256=compiler_digest(),
                        blood=read([COMPILER, '--version']),
                        streaming=transcript(tmp, builds), rollback_flags=['--no-flow'])
        for variant, folder in [('talos', out), ('v0.3', out / 'rollback')]:
            snapshot = tmp / variant
            snapshot.mkdir()
            run(['tar', '-xf', '-'], cwd=snapshot, input=archive)
            manifest[variant + '_app'] = package(snapshot, folder, variant, builds[variant])
            run([sys.executable, ROOT / 'tests/check_ichor.py', '--binaries',
                 builds['release'][0]['ichor'], folder / 'ichor'], timeout=120)
        (out / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
        sums = ''.join(f'{sha(p)}  {p.relative_to(out)}\n' for p in sorted(out.rglob('*')) if p.is_file())
        (out / 'SHA256SUMS').write_text(sums)
        run(['shasum', '-a', '256', '-c', 'SHA256SUMS'], cwd=out)
        if os.path.lexists(dest):
            raise RuntimeError(f'{dest} appeared during packaging')
        out.rename(dest)
    print(f'Local builds ready in {dest}')


if __name__ == '__main__':
    main()
