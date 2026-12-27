"""Exercise the optimizer against real emitted IR as well as final machine code."""
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

from compiler.driver import blood_path
from compiler.loops import rewrite

ROOT = Path(__file__).resolve().parents[1]


def program():
    template = (ROOT / 'tests/loops.blood.in').read_text()
    code = ['namespace loops']
    checks = []
    for width, op in [(8, '^'), (16, '&'), (32, '|'), (64, '^')]:
        ty = f'u{width}'
        mask = (1 << (width - 1)) + 35
        value = 'i' if width == 64 else f'i.to_{ty}()'
        code.append(template.replace('BITS', str(width)).replace('TYPE', ty)
                    .replace('OP', op).replace('CONVERT', value))
        checks.append(f'if !check{width}(n, n + 1, {mask}) || !check{width}(n, 0, {mask}) '
                      f'{{ return {width}u8 }}')
    code.append('''pub fn main() -> u8 {
        for n in 0..98 {
    ''' + '\n'.join(checks) + '''
        }
        0u8
    }''')
    return '\n'.join(code)


class LoopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name)
        cls.package = cls.root / 'src'
        cls.package.mkdir()
        (cls.package / 'main.blood').write_text(program())
        (cls.package / 'package.blood').write_text('Package { name: "loops", entry: "loops.main" }\n')
        blood = blood_path()
        if '/' in blood:
            blood = str(Path(blood).resolve())
        subprocess.run([blood, 'build', '--release', '--emit', 'ir', '-o', cls.root / 'ir'],
                       cwd=cls.package, check=True)
        cls.module = next(body for path in (cls.root / 'ir').glob('*.ll')
                          if 'loops_loops.map32$' in (body := path.read_text())
                          and re.search(r'^define .*loops_loops.map32\$', body, re.M))

    def test_boundaries_and_capacity(self):
        exe = self.root / 'loops'
        build = subprocess.run([ROOT / 'talos', 'build', self.package, '-o', exe],
                               text=True, stdout=subprocess.PIPE, check=True)
        for bits in (8, 16, 32, 64):
            for fn in ('copy', 'map', 'fill', 'left', 'right'):
                self.assertIn(f'loops_loops.{fn}{bits}\n', build.stdout, build.stdout)
        subprocess.run([exe], check=True, timeout=15)

    def test_unsupported_effect_or_stride_leaves_scalar_loop(self):
        name = 'loops_loops.map32'
        self.assertIn((name, 'or', 32), rewrite(self.module)[1])
        for before, after in [(' = or i32 ', ' = add nsw i32 '),
                              (' = load i32,', ' = load volatile i32,'),
                              (' = add nuw i64 ', ' = sub nuw i64 '),
                              ('ptr noalias ', 'ptr '),
                              ('  br label %bp_pre_', '  call void @observable()\n  br label %bp_pre_')]:
            changed = self.module.replace(before, after)
            self.assertNotIn(name, [n for n, _, _ in rewrite(changed)[1]])

    def test_direction_and_checked_add_must_match(self):
        # Reading from behind while moving forward can propagate newly
        # written values. A bulk move would copy the original values.
        for fn, before, after in [
            ('left32', '@llvm.uadd.with.overflow.', '@llvm.usub.with.overflow.'),
            ('right32', ' = sub nuw i64 ', ' = add nuw i64 '),
            ('right32', ' = icmp ugt i64 ', ' = icmp uge i64 '),
        ]:
            name = 'loops_loops.' + fn
            with self.subTest(function=fn, change=after):
                self.assertIn(name, [n for n, _, _ in rewrite(self.module)[1]])
                changed = self.module.replace(before, after)
                self.assertNotIn(name, [n for n, _, _ in rewrite(changed)[1]])

    def test_idempotent(self):
        optimized, changes = rewrite(self.module)
        self.assertTrue(changes)
        self.assertIn('or <4 x i32>', optimized)
        self.assertEqual(rewrite(optimized), (optimized, []))
