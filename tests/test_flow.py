"""Exercise the borrowed and owned paths, including callers in other shards."""
import ctypes
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from compiler import flow
from compiler.driver import blood_path

ROOT = Path(__file__).resolve().parents[1]

# The two exits return distinct values even though this probe never allocates.
# Both are callable through the platform C ABI.
MODEL = '''target triple = "arm64-apple-darwin"
define hidden fastcc i64 @blood$example.update$abc(ptr noalias nonnull align 8 dereferenceable(24) %arg_0) {
entry_alloca:
  br label %bb_0
bb_0:
  %data = load ptr, ptr %arg_0, align 8
  %lp = getelementptr i8, ptr %arg_0, i64 8
  %len = load i64, ptr %lp, align 8
  %cp = getelementptr i8, ptr %lp, i64 8
  br label %check0
''' + ''.join(f'''check{i}:
  %cap{i} = load i64, ptr %cp, align 8
  %zero{i} = icmp eq i64 %cap{i}, 0
  br i1 %zero{i}, label %detach, label %check{i+1}
''' for i in range(3)) + '''check3:
  ret i64 %len
detach:
  %copy = call ptr @__blood_buf_cow_t_probe(ptr %arg_0)
  store i64 77, ptr %cp, align 8
  ret i64 42
}

define ptr @__blood_buf_cow_t_probe(ptr %p) {
  ret ptr %p
}

define i64 @probe(ptr %b) {
  %r = call fastcc i64 @blood$example.update$abc(ptr %b)
  ret i64 %r
}
'''


class FlowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.path = self.tmp / 'input.ll'
        self.path.write_text(MODEL)

    def test_guard_both_outcomes(self):
        self.assertEqual(flow.optimize([self.path]), [('example.update', 3, 0)])
        optimized = self.path.read_text()
        self.assertEqual(optimized.count('br i1 false,'), 3)
        self.assertEqual(flow.optimize([self.path]), [])
        self.assertEqual(self.path.read_text(), optimized)
        lib = self.tmp / 'guard.dylib'
        subprocess.run(['clang', '-Wno-override-module', '-O3', '-shared', self.path, '-o', lib], check=True)
        probe = ctypes.CDLL(str(lib)).probe
        probe.restype, probe.argtypes = ctypes.c_uint64, [ctypes.c_void_p]
        for cap in (0, 8, 100, 2**63):
            b = (ctypes.c_uint64 * 3)(0, 8, cap)
            self.assertEqual(probe(b), 8 if cap else 42)
            self.assertEqual(b[2], cap or 77)
            self.assertEqual(probe(b), 8)

    def test_mutation_escape_recursion_and_unknown_callees(self):
        for line in ('store i64 0, ptr %cp, align 8', 'store i64 1, ptr %lp, align 8',
                     'store ptr null, ptr %arg_0, align 8',
                     'call void @save(ptr %cp)', '%addr = ptrtoint ptr %arg_0 to i64',
                     '%r = call fastcc i64 @blood$example.update$abc(ptr %arg_0)',
                     '%r = call fastcc i64 @blood$example.unknown$abc(ptr %arg_0)',
                     '%new = getelementptr i8, ptr %cp, i64 -8',
                     'call fastcc void @blood$example.other$abc(ptr %arg_0, ptr %cp)'):
            with self.subTest(line=line):
                self.reject(MODEL.replace('  br label %check0', '  ' + line + '\n  br label %check0'))

    def reject(self, program):
        self.assertNotEqual(program, MODEL)
        self.path.write_text(program)
        self.assertEqual(flow.optimize([self.path]), [])
        self.assertEqual(self.path.read_text(), program)

    def test_cfg_receiver_and_budget(self):
        for old, new in [('noalias ', ''), ('dereferenceable(24)', 'dereferenceable(16)'),
                         ('arm64-', 'arm-'), ('__blood_buf_cow_t_', '__other_'),
                         ('entry_alloca:', 'start:\n  br label %entry_alloca\nentry_alloca:'),
                         ('check0:', 'check0: store i64 0, ptr %cp, align 8'),
                         ('  br label %check0', '  br i1 true, label %check0, label %detach'),
                         ('  br label %bb_0', '  call void @work()\n  br label %bb_0')]:
            with self.subTest(new=new):
                self.reject(MODEL.replace(old, new))
        self.path.write_text(MODEL)
        with patch.object(flow, 'VERSION_BUDGET', 1):
            self.assertEqual(flow.optimize([self.path]), [])

    def test_external_call_must_resolve_to_its_own_definition(self):
        callee = self.tmp / 'callee.ll'
        signature = 'fastcc i64 @blood$example.keep$xyz(ptr noalias nonnull align 8 dereferenceable(24) %arg_0)'
        program = MODEL.replace('  br label %check0',
                                '  %r = call fastcc i64 @blood$example.keep$xyz(ptr %arg_0)\n'
                                '  br label %check0') + 'declare hidden ' + signature + '\n'
        self.path.write_text(program)
        for linkage in ('internal', 'hidden'):
            callee.write_text(MODEL.splitlines()[0] + '\n' + f'define {linkage} {signature}' +
                              ' {\nentry_alloca:\n  ret i64 0\n}\n')
            changes = flow.optimize([self.path, callee])
            self.assertEqual(changes, [] if linkage == 'internal' else [('example.update', 3, 1)])

    def test_rejects_incompatible_attributes_and_nonlocal_prologue_stores(self):
        self.reject(MODEL.replace(') {\nentry_alloca:', ') #0 {\nentry_alloca:') +
                    'attributes #0 = { alwaysinline }\n')
        base = MODEL.replace('dereferenceable(24)', 'dereferenceable(32)')
        self.reject(base.replace('  br label %bb_0',
                                  '  %value = zext i8 0 to i64\n  %slot_3 = getelementptr i8, ptr %arg_0, i64 24\n'
                                  '  store i64 %value, ptr %slot_3, align 8\n  br label %bb_0'))

    def test_blood_transitive_effects_and_opt_out(self):
        pkg = self.tmp / 'pkg'
        pkg.mkdir()
        (pkg / 'package.blood').write_text('Package { name: "effects", entry: "effects.main" }\n')
        (pkg / 'main.blood').write_bytes((ROOT / 'tests/flow.blood.in').read_bytes())
        blood = blood_path()
        stock = self.tmp / 'stock'
        subprocess.run([Path(blood).resolve() if '/' in blood else blood, 'build', '--release', '-o', stock],
                       cwd=pkg, check=True)
        subprocess.run([stock], check=True, timeout=10)
        for flags in ([], ['--no-flow']):
            exe = self.tmp / 'program'
            log = subprocess.check_output([ROOT / 'talos', 'build', pkg, '-o', exe, *flags], text=True)
            changes = [s.strip() for s in log.splitlines() if s.strip().startswith('flow ')]
            self.assertEqual(changes, [] if flags else ['flow   3 guards, 2 direct callees  effects_effects.Buffer.update'])
            subprocess.run([exe], check=True, timeout=10)
