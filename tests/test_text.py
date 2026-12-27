"""End-to-end tests for vectorized prefixes, stack vectors and literal arguments."""
import json
import os
from pathlib import Path
import random
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from compiler import specialize, stack, text
from compiler.driver import blood_path, llvm_tools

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
        for expected in ('16 lanes  runs_runs.scan', '4 lanes  runs_runs.widen\n',
                         '4 lanes  runs_runs.widen_slice',
                         '1024 B  runs_runs.histogram', 'choose  arg2=true', 'choose  arg2=false'):
            self.assertIn(expected, log)
        self.assertNotIn('runs_runs.keep', log)
        for binary in (ref, exe):
            subprocess.run([binary], check=True, timeout=30)

    def test_prefix_rejects_effects_and_wrong_increment(self):
        out, changed = text.rewrite(self.ir)
        self.assertEqual(sorted(changed), [('runs_runs.scan', 16), ('runs_runs.widen', 4),
                                           ('runs_runs.widen_slice', 4)])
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

    def test_slice_requires_private_initialized_descriptor(self):
        fn = next(m[0] for m in text.FUNCTION.finditer(self.ir) if '.widen_slice$' in m[1])
        ir = re.search(r'^target triple = .+\n', self.ir, re.M)[0] + fn
        out, changed = text.rewrite(ir, probe=True)
        self.assertEqual(changed, [('runs_runs.widen_slice', 4)])
        self.assertEqual(text.rewrite(ir), (out, changed))
        self.assertIn('store <4 x i32>', out)
        self.assertNotIn('.capp =', out)
        # The original loop, including all three trap edges, stays intact.
        head = re.search(r'(?m)^\w+:\n(?:  %\w+ = load i64, .+\n){2}  %\w+ = icmp ult i64', fn)
        self.assertIn(fn[head.start():], out)
        init, slot = re.search(r'(store { ptr, i64 } %\w+, ptr (%slot_\d+), align 8)', ir).groups()
        borrow = re.search(r'  %\w+ = call fastcc { ptr, i64 } .+\n  ' + re.escape(init), ir)[0]
        bypass = ('  %skip = icmp eq i64 %arg_1, 0\n  br i1 %skip, label %ready, label %borrow\n'
                  f'borrow:\n{borrow}\n  br label %ready\nready:')
        field = f'%field = getelementptr inbounds {{ ptr, i64 }}, ptr {slot}, i64 0, i32 1'
        read = ir.replace(init, init + f'\n  {field}\n  %len = load i64, ptr %field, align 8')
        self.assertEqual(text.rewrite(read)[1], changed)
        trap = re.findall(r'label %(idx_trap_\d+),', ir)[-1]
        for old, new in [
            (init, ''), (init, init + '\n  ' + init), (borrow, bypass),
            (init, init + f'\n  call void @escape(ptr {slot})'),
            (init, init + f'\n  store ptr null, ptr {slot}, align 8'),
            (init, init + f'\n  {field}\n  store i64 42, ptr %field, align 8'),
            (init, init + f'\n  {field}\n  call void @escape(ptr %field)'),
            ('Vec.view_of_mut_', 'Vec.view_of_'),
            ('(ptr %arg_0)', '(ptr %arg_2_ptr)'),
            ('ptr noalias nonnull', 'ptr nonnull'),
            (' = load { ptr, i64 },', ' = load volatile { ptr, i64 },'),
            (' = extractvalue { ptr, i64 }', ' = extractvalue { ptr, i32 }'),
            ('@__blood_trap_bounds(', '@different_bounds('),
            ('@__blood_trap_integer_overflow(', '@different_overflow('),
            (f'label %{trap},', 'label %entry_alloca,'),
            ('  store i32 ', '  call void @effect()\n  store i32 '),
        ]:
            with self.subTest(new=new):
                modified = ir.replace(old, new)
                self.assertNotEqual(ir, modified)
                self.assertEqual(text.rewrite(modified), (modified, []))

    def write_library(self, src, *, cow):
        if cow:
            program = (ROOT / 'tests/borrowed.blood.in').read_text()
        else:
            program = (self.src / 'main.blood').read_text() + (
                '\n@export("runs_check")\npub fn run_check() -> u8 { main() }\n')
        (src / 'main.blood').write_text(program)
        (src / 'package.blood').write_text(
            'Package { name: "runs", entry: "runs.main", ffi: Ffi { symbols: ["runs_*"] } }\n')

    def test_inlined_borrow_and_detach(self):
        # Exercise the library pipeline. The frontend inlines view_of_mut
        # into a quoted exit block, sometimes retaining a detach branch.
        try:
            llvm = llvm_tools()
        except ValueError as error:
            self.skipTest(str(error))
        for cow in (False, True):
            with self.subTest(cow=cow), tempfile.TemporaryDirectory() as tmp:
                src = Path(tmp)
                self.write_library(src, cow=cow)
                subprocess.run([self.blood, 'build', 'runs', '--release', '--emit', 'staticlib',
                                '--opt', '0', '--lto', 'full', '-o', 'input.a'], cwd=src, check=True)
                subprocess.run([llvm / 'llvm-link', 'input.a', '-o', 'input.bc'], cwd=src, check=True)
                ir = subprocess.check_output([llvm / 'llvm-dis', 'input.bc', '-o', '-'], cwd=src, text=True)
                out, changed = text.rewrite(ir)
                fn = 'runs_runs.' + ('Buffer.' if cow else '') + 'widen_slice'
                self.assertIn((fn, 4), changed)
                subprocess.run([llvm / 'opt', '-passes=verify', '-disable-output', '-'],
                               input=out, text=True, cwd=src, check=True)
                part = next(m[0] for m in text.FUNCTION.finditer(ir) if '.widen_slice$' in m[1])
                self.assertEqual('__blood_buf_cow_t_' in part, cow)
                broken = [('view_of_mut_', 'view_of_'), ('@__blood_buf_empty', '@other'),
                          ('icmp eq i64', 'icmp ne i64'), ('noalias nonnull', 'nonnull')]
                if cow:
                    broken += [('__blood_buf_cow_t_Buf_u32_', 'unknown_'),
                               ('extractvalue { ptr, i64, i64 }', 'extractvalue { ptr, i64 }')]
                for old, new in broken:
                    self.assertIn(old, part)
                    modified = ir.replace(part, part.replace(old, new))
                    self.assertNotIn((fn, 4), text.rewrite(modified)[1], old)

    def test_borrowed_library_preserves_the_other_row(self):
        # A well-formed vector store can still be wrong if it points at
        # the shared backing buffer. Run the exported ABI after codegen.
        try:
            llvm_tools()
        except ValueError as error:
            self.skipTest(str(error))
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            src = folder / 'src'
            src.mkdir()
            self.write_library(src, cow=True)
            probe = folder / 'probe.c'
            probe.write_text('''#include "runs.h"
#include <stdint.h>
int main(void) {
    const uint32_t tags[] = { 0, 256, 0x80000000u };
    for (unsigned i = 0; i < sizeof(tags)/sizeof(tags[0]); ++i) {
        for (uint64_t n = 0; n <= 65; ++n) {
            uint64_t first = n ? (tags[i] | 47u) : 31u;
            if (runs_check(n, tags[i]) != n + 31 + first) return 1;
        }
    }
    return 0;
}
''')
            for label, flags in [('scalar', ['--no-text']), ('vector', [])]:
                with self.subTest(label=label):
                    lib, exe = folder / (label + '.a'), folder / label
                    log = subprocess.check_output([ROOT / 'talos', 'build', src, '--emit', 'staticlib',
                                                   '--entry', 'runs', '--emit-header', folder / 'runs.h',
                                                   '-o', lib, *flags], text=True)
                    self.assertEqual('4 lanes  runs_runs.Buffer.widen_slice' in log, label == 'vector')
                    subprocess.run([os.environ.get('CLANG', 'clang'), '-O2', probe, lib, '-o', exe],
                                   check=True)
                    subprocess.run([exe], timeout=10, check=True)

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
