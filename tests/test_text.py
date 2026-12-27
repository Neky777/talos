"""End-to-end tests for vectorized prefixes, stack vectors and literal arguments."""
import json
from pathlib import Path
import random
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from compiler import specialize, stack, text
from compiler.driver import blood_path

ROOT = Path(__file__).resolve().parents[1]


class TextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.path = Path(tmp.name)
        cls.src = cls.path / 'src'
        cls.src.mkdir()
        source = (ROOT / 'tests/prefix.blood.in').read_text()
        (cls.src / 'main.blood').write_text(source)
        (cls.src / 'package.blood').write_text('Package { name: "runs", entry: "runs.main" }\n')
        blood = blood_path()
        cls.blood = Path(blood).resolve() if '/' in blood else blood
        subprocess.run([cls.blood, 'build', '--release', '--emit', 'ir', '-o', cls.path / 'ir'],
                       cwd=cls.src, check=True)
        cls.ir = next(s for path in (cls.path / 'ir').glob('*.ll')
                      if re.search(r'^define .*runs_runs\.scan\$', s := path.read_text(), re.M))

    def test_all_bytes_positions_and_fallback(self):
        ref, exe = self.path / 'stock', self.path / 'new'
        subprocess.run([self.blood, 'build', '--release', '-o', ref], cwd=self.src, check=True)
        log = subprocess.check_output([ROOT / 'talos', 'build', self.src, '-o', exe], text=True)
        for expected in ('16 lanes  runs_runs.scan', '4 lanes  runs_runs.widen',
                         '1024 B  runs_runs.histogram', 'choose  arg2=true', 'choose  arg2=false'):
            self.assertIn(expected, log)
        self.assertNotIn('runs_runs.keep', log)
        for binary in (ref, exe):
            subprocess.run([binary], check=True, timeout=30)

    def test_prefix_rejects_effects_and_wrong_increment(self):
        out, changed = text.rewrite(self.ir)
        self.assertEqual(sorted(changed), [('runs_runs.scan', 16), ('runs_runs.widen', 4)])
        self.assertEqual(text.rewrite(out), (out, []))
        for original, replacement in [
            (' = load i8,', ' = load volatile i8,'),
            (' = icmp ugt i8 ', ' = icmp uge i8 '),
            (' = add nuw i64 ', ' = sub nuw i64 '),
            ('ptr noalias readonly ', 'ptr readonly '),
            (' = icmp ult i8 ', ' = icmp slt i8 '),
        ]:
            modified = self.ir.replace(original, replacement)
            self.assertNotEqual(self.ir, modified)
            self.assertEqual(text.rewrite(modified), (modified, []))
        modified = re.sub(r'(?m)^  %\w+ = icmp ult i8', r'  call void @effect()\n\g<0>', self.ir)
        self.assertNotEqual(self.ir, modified)
        self.assertEqual(text.rewrite(modified), (modified, []))

    def test_probe_requires_a_common_exit_with_no_live_header_values(self):
        blocks = {'head': ['%i = load i64, ptr %slot_1, align 8', 'br i1 %test, label %body, label %done'],
                  'done': ['br label %end'], 'stop': ['br label %end'], 'end': ['ret i64 0']}

        def target(**changes):
            return text.direct_exit({**blocks, **changes}, 'head', 'done', 'stop')

        self.assertEqual(target(), 'stop')
        self.assertFalse(target(end=['ret i64 %i']))
        self.assertFalse(target(end=['%x = phi i64 [ 0, %done ], [ 1, %stop ]', 'ret i64 %x']))
        self.assertFalse(target(done=['br label %done']))
        self.assertFalse(target(stop=['call void @effect()', 'br label %end']))

    def test_stack_rejects_address_escape_and_large_frames(self):
        updated, changed = stack.rewrite(self.ir)
        self.assertEqual(changed, [('runs_runs.histogram', 1024)])
        self.assertIn('alloca [1024 x i8], align 16', updated)
        self.assertEqual(stack.rewrite(updated), (updated, []))
        with patch.object(stack, 'FRAME_BUDGET', 1023):
            self.assertEqual(stack.rewrite(self.ir), (self.ir, []))
        for pattern in [r'(%slot_\d+) = alloca %S_\w+, align 8',
                        r'(%bg\d+_h) = load ptr, ptr %slot_\d+, align 8',
                        r'(%bgep_\d+) = getelementptr inbounds i32, ptr %bg\d+_h, i64 %\w+']:
            modified = re.sub(pattern, r'\g<0>\n  call void @save_address(ptr \1)', self.ir)
            self.assertNotEqual(self.ir, modified)
            self.assertEqual(stack.rewrite(modified), (modified, []))

    def test_specialization_keeps_the_dynamic_call(self):
        path = self.path / 'calls.ll'
        path.write_text(self.ir)
        changes = specialize.optimize([path])
        self.assertEqual({(i, val) for name, i, val, _ in changes if name.endswith('.choose')},
                         {(2, 'true'), (2, 'false')})
        after = path.read_text()
        self.assertRegex(after, r'call fastcc i64 @blood\$runs_runs\.choose\$\w+\(.*i1 %')
        self.assertIn('zext i1 true to i8', after)
        self.assertIn('zext i1 false to i8', after)
        self.assertEqual(specialize.optimize([path]), [])
        self.assertEqual(path.read_text(), after)

    def test_streaming_ascii_report(self):
        exe = self.path / 'ascii'
        subprocess.run([ROOT / 'talos', 'build', ROOT / 'examples/ascii', '-o', exe], check=True)
        rng = random.Random(374)
        for data in (b'', b'\x00\n', b'x' * 131075, b'\tA\nB', b'a' * 65535 + b'!\n' + b'x' * 65538,
                     bytes(range(256)) * 320, rng.randbytes(85001)):
            runs = list(re.finditer(rb'[\x20-\x7e]+', data))
            longest = max(runs, key=lambda m: len(m[0]), default=None)
            want = dict(bytes=len(data), printable=sum(len(m[0]) for m in runs),
                        runs=len(runs), offset=longest.start() if longest else 0,
                        longest=len(longest[0]) if longest else 0)
            actual = subprocess.check_output([exe], input=data, timeout=10)
            self.assertEqual(json.loads(actual), want)
