"""End-to-end checks in scratch copies, with no changes in ICHOR."""
import argparse
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from compiler.driver import blood_path, run
from compiler.flow import BLOCK, blocks_of
from compiler.loops import FUNCTION


def single_borrow(body):
    """One mutable borrow on every returning path, outside all cycles."""
    blocks = blocks_of(body)
    sites = [label for label, lines in blocks.items() for line in lines
             if 'call fastcc { ptr, i64 } @blood$std.Vec.view_of_mut_' in line
             and line.endswith('(ptr %arg_0)')]
    if (len(sites) != 1 or body.count('Vec.view_of_mut_') != 1
            or '@__blood_buf_cow_' in body):
        return False
    edges = {}
    for name, lines in blocks.items():
        if not lines or not lines[-1].startswith(('br ', 'ret ', 'unreachable')):
            return False
        edges[name] = re.findall(rf'label %({BLOCK})', lines[-1])

    def reachable(start):
        seen, work = set(), list(start)
        while work:
            node = work.pop()
            if node not in seen:
                seen.add(node)
                if node != sites[0]:
                    work.extend(edges[node])
        return seen

    before = reachable(['entry_alloca'])
    after = reachable(edges[sites[0]])
    exits = {key for key, code in blocks.items() if code[-1].startswith('ret ')}
    return bool(sites[0] in before and sites[0] not in after
                and exits and exits <= after and not exits & before)


def check_borrow(blood, pkg, tmp):
    # ICHOR 0.12 borrows its row once in source. There are no longer any
    # repeated Vec detach guards for TALOS to version in this function.
    ir = tmp / 'row-ir'
    run([blood, 'build', '--release', '--emit', 'ir', '-o', ir], cwd=pkg)
    rows = [m[2] for path in ir.glob('*.ll') for m in FUNCTION.finditer(path.read_text())
            if '.Row.write_run$' in m[1]]
    if len(rows) != 1 or not single_borrow(rows[0]):
        raise RuntimeError('Missing buffer optimization or single row borrow')
    print('PASS: Row.write_run borrows once outside its loops', flush=True)


def compare(pkg, tmp, inputs, args, required, check_flow=False):
    ref, test = tmp / 'original', tmp / 'candidate'
    blood = blood_path()
    if '/' in blood:
        blood = Path(blood).resolve()
    run([blood, 'build', '--release', '-o', ref], cwd=pkg)
    log = run([ROOT / 'talos', 'build', pkg, '-o', test],
              text=True, stdout=subprocess.PIPE).stdout
    print(log, end='')
    if not all('.' + name + '\n' in log for name in required):
        raise RuntimeError('Expected optimizations were not applied')
    if check_flow and not any(line.strip().startswith('flow ') and line.endswith('.Row.write_run')
                              for line in log.splitlines()):
        check_borrow(blood, pkg, tmp)
    return test, compare_outputs(ref, test, inputs, args)


def compare_outputs(ref, test, inputs, args):
    count, size = 0, 0
    for index, data in enumerate(inputs):
        # ICHOR advances revision once per read. Pipe boundaries can change
        # between runs even on the same executable. Rewind a regular file.
        with tempfile.TemporaryFile() as source:
            source.write(data)
            source.seek(0)
            a = run([ref, *args], stdin=source, capture_output=True, timeout=30)
            source.seek(0)
            b = run([test, *args], stdin=source, capture_output=True, timeout=30)
        if (a.stdout, a.stderr) != (b.stdout, b.stderr):
            raise RuntimeError(f'Differential test failed at input {index}')
        output = a.stdout if args else a.stderr
        if not output:
            raise RuntimeError(f'Differential test failed at input {index}')
        count, size = index + 1, len(output)
    if not count:
        raise RuntimeError('No differential inputs')
    print(f'PASS: {count} matching input cases', flush=True)
    return size


def samples():
    yield b''
    yield bytes(range(256))
    yield ('A\u0301\u0327 🇷🇺 👩🏽‍💻 中文 \u200d\ufe0e\ufe0f\r\n' * 2000).encode()
    gen = random.Random(17)
    for width in (1, 2, 3, 4, 7, 8, 15, 16, 31, 79, 80, 81, 1000):
        # Exercise both directions of overlapping moves, blank padding and
        # double-width boundaries. Keep edited rows in the visible frame.
        yield b''.join(
            ('0123456789中Abc' * 5 + f'\x1b[{gen.randint(1, 80)}G'
             f'\x1b[{width}{op}\r\n').encode()
            for op in 'P@X' * 6
        )
    for _ in range(32):
        yield gen.randbytes(gen.randrange(1, 65536))


def main():
    p = argparse.ArgumentParser()
    p.add_argument('ichor', type=Path, nargs='?')
    p.add_argument('--binaries', type=Path, nargs=2, metavar=('REFERENCE', 'CANDIDATE'))
    args = p.parse_args()
    if bool(args.ichor) == bool(args.binaries):
        p.error('Supply either the ICHOR checkout or --binaries REFERENCE CANDIDATE')
    if args.binaries:
        compare_outputs(*[path.resolve() for path in args.binaries], samples(), ['--json'])
        return
    source = args.ichor.resolve()
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        pkg = tmp / 'src'
        pkg.mkdir()
        for path in source.glob('*.blood'):
            shutil.copyfile(path, pkg / path.name)
        exe, _ = compare(pkg, tmp, samples(), ['--json'],
                         ['cell_width', 'Row.archive_prefix', 'Row.edit', 'Row.erase'], check_flow=True)
        for script in ('pty_smoke.py', 'session.py'):
            run([sys.executable, source / 'tests' / script, exe])
        shutil.copyfile(ROOT / 'tests/width.blood.in', pkg / 'main.blood')
        _, size = compare(pkg, tmp, [b''], [], ['cell_width', 'pictograph', 'emoji_candidate', 'plain_pair'])
        if size != (0x110000 + 3) * 3 + 256:
            raise RuntimeError(f'Unexpected classifier output length: {size}')
        print(f'PASS: {size:,} identical classifier bytes')


if __name__ == '__main__':
    main()
