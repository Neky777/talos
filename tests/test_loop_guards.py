"""Execute the generated preheaders with a sentinel in place of the scalar loop."""
import ctypes as c
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from compiler.loops import Plan, fast_path


class Vec(c.Structure):
    _fields_ = [('data', c.c_void_p), ('length', c.c_uint64), ('cap', c.c_uint64)]


def probe(kind):
    append = kind in ('copy', 'xor')
    plan = Plan('original', '%index', '%limit', ('%next', '%tmp', '%item'), '%dst',
                32, kind, source='%src' if append else '', operand='%arg', cow=not append)
    # A bypass updates the induction variable. Returning the original index
    # means control went to Blood before a single element was touched.
    return f"""define i64 @probe_{kind}(ptr %dst, ptr %src, i64 %i, i64 %n, i64 %d) {{
entry:
  %index = alloca i64, align 8
  %limit = alloca i64, align 8
  %arg = alloca i64, align 8
  %next = alloca i64, align 8
  %tmp = alloca i64, align 8
  %item = alloca i64, align 8
  store i64 %i, ptr %index, align 8
  store i64 %n, ptr %limit, align 8
  store i64 %d, ptr %arg, align 8
{fast_path(plan)}
original:
  %result = load i64, ptr %index, align 8
  ret i64 %result
}}
"""


class GuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = tempfile.TemporaryDirectory()
        cls.addClassCleanup(root.cleanup)
        path = Path(root.name) / 'guards.so'
        kinds = ['copy', 'xor', 'shift', 'rshift', 'fill']
        ir = ('declare void @llvm.memmove.p0.p0.i64(ptr, ptr, i64, i1 immarg)\n'
              'declare void @llvm.memcpy.p0.p0.i64(ptr, ptr, i64, i1 immarg)\n'
              + ''.join(map(probe, kinds)))
        subprocess.run([os.environ.get('CLANG', 'clang'), '-O3', '-fPIC', '-shared',
                        '-Wno-override-module', '-x', 'ir', '-', '-o', path],
                       input=ir, text=True, check=True)
        lib = c.CDLL(str(path))
        cls.probes = {}
        for key in kinds:
            fn = getattr(lib, 'probe_' + key)
            fn.argtypes = [c.POINTER(Vec)] * 2 + [c.c_uint64] * 3
            fn.restype = c.c_uint64
            cls.probes[key] = fn

    def setUp(self):
        self.data = (c.c_uint32 * 32)(*range(32))
        self.base = c.addressof(self.data)

    def fallback(self, kind, dst, src, i, n, d=0):
        before = bytes(self.data), bytes(dst)
        self.assertEqual(self.probes[kind](dst, src, i, n, d), i)
        self.assertEqual((bytes(self.data), bytes(dst)), before)

    def test_copy_requires_space_bounds_and_disjoint_payloads(self):
        for kind in ('copy', 'xor'):
            src = Vec(self.base, 8, 8)
            self.fallback(kind, Vec(self.base + 32, 0, 8), src, 1, 9)
            self.fallback(kind, Vec(self.base + 32, 1, 8), src, 0, 8)
            self.fallback(kind, Vec(self.base + 4, 0, 8), src, 0, 8)
            self.fallback(kind, Vec(self.base, 0, 8), Vec(self.base + 4, 8, 8), 0, 8)
            self.fallback(kind, Vec(self.base, 2**64 - 1, 2**64 - 1), src, 0, 8)
            # Exactly adjacent ranges are legal.
            out = Vec(self.base + 32, 0, 8)
            self.assertEqual(self.probes[kind](out, src, 0, 8, 0), 8)
            self.assertEqual(out.length, 8)
            self.assertEqual(self.data[:8], self.data[8:16])

    def test_detach_bounds_and_overflow_take_original_path(self):
        shared = Vec(self.base, 16, 0)
        owned = Vec(self.base, 16, 16)
        for kind in ('shift', 'fill'):
            self.fallback(kind, shared, None, 0, 8, 1)
            self.fallback(kind, owned, None, 1, 17)
        self.fallback('shift', owned, None, 1, 15, 2)
        self.fallback('shift', owned, None, 1, 8, 2**64 - 1)
        self.fallback('rshift', shared, None, 16, 3, 1)
        self.fallback('rshift', owned, None, 17, 0, 1)
        self.fallback('rshift', owned, None, 16, 2**64 - 1, 2)
        self.assertEqual(self.probes['rshift'](owned, None, 16, 3, 1), 4)
        self.assertEqual(self.data[4:16], list(range(3, 15)))
