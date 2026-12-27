import random
import unittest

from compiler.ranges import COMPARE, Trace, Unsupported, parse
from compiler.tables import pack


def trace(body):
    text = ('define hidden fastcc noundef i1 @"blood$test"(i8 noundef %arg_0) #0 {\n'
            'entry_alloca:\n' + body + '\n}\n')
    return Trace(*parse(text)).partition('blood$test')


def expand(runs):
    return [value for (lo, value), (hi, _) in zip(runs, runs[1:] + [(256, 0)])
            for _ in range(lo, hi)]


class ClassifierTests(unittest.TestCase):
    def test_shared_interval_does_not_extend_caller_or_discount_work(self):
        text = '''define internal fastcc i1 @"blood$leaf"(i8 noundef %arg_0) #0 {
entry_alloca:
  %p = icmp ult i8 %arg_0, 200
  ret i1 %p
}
define hidden fastcc i1 @"blood$test"(i8 noundef %arg_0) #0 {
entry_alloca:
  %point = icmp eq i8 %arg_0, 42
  %a = call fastcc i1 @"blood$leaf"(i8 %arg_0)
  %b = call fastcc i1 @"blood$leaf"(i8 %arg_0)
  %both = and i1 %a, %b
  %out = xor i1 %both, %point
  ret i1 %out
}
'''
        interpreter = Trace(*parse(text))
        for _ in range(2):
            self.assertEqual(interpreter.partition('blood$test'), [(0, 1), (42, 0), (43, 1), (200, 0)])
            # Four intervals, each including two calls to a two-instruction body.
            self.assertEqual(interpreter.budget, 3_000_000 - 4 * (6 + 2 * 2))
        # Revisiting the independent leaf at the root can reuse just its
        # two proofs. Each must still cost two instructions.
        self.assertEqual(interpreter.partition('blood$leaf'), [(0, 1), (200, 0)])
        self.assertEqual(interpreter.budget, 3_000_000 - 4)
        shifted = text.replace('  %b = call fastcc i1 @"blood$leaf"(i8 %arg_0)',
                               '  %shift = add i8 %arg_0, 80\n  %b = call fastcc i1 @"blood$leaf"(i8 %shift)')
        self.assertEqual(expand(Trace(*parse(shifted)).partition('blood$test')),
                         [((x < 200 and (x + 80) % 256 < 200) != (x == 42)) for x in range(256)])

    def test_proof_stops_before_trap_in_callee(self):
        text = '''define internal fastcc i1 @"blood$leaf"(i8 noundef %arg_0) #0 {
entry_alloca:
  %p = icmp uge i8 %arg_0, 254
  br i1 %p, label %fail, label %ok
fail:
  unreachable
ok:
  ret i1 true
}
define hidden fastcc i1 @"blood$test"(i8 noundef %arg_0) #0 {
entry_alloca:
  %point = icmp eq i8 %arg_0, 42
  %a = call fastcc i1 @"blood$leaf"(i8 %arg_0)
  ret i1 %a
}
'''
        with self.assertRaises(Unsupported):
            Trace(*parse(text)).partition('blood$test')

    def test_caller_cannot_hide_an_unvisited_interval_in_a_later_table(self):
        text = '''define internal fastcc i1 @"blood$leaf"(i8 noundef %arg_0) #0 {
entry_alloca:
  %bad = icmp eq i8 %arg_0, 199
  br i1 %bad, label %fail, label %ok
fail:
  unreachable
ok:
  ret i1 true
}
define hidden fastcc i1 @"blood$test"(i8 noundef %arg_0) #0 {
entry_alloca:
  %skip = icmp eq i8 %arg_0, 199
  br i1 %skip, label %skipcase, label %check
skipcase:
  ret i1 false
check:
  %v = call fastcc i1 @"blood$leaf"(i8 %arg_0)
  ret i1 %v
}
'''
        trace = Trace(*parse(text))
        self.assertEqual(trace.partition('blood$test'), [(0, 1), (199, 0), (200, 1)])
        self.assertIn(('blood$leaf', 0), trace.intervals)
        with self.assertRaises(Unsupported):
            trace.partition('blood$leaf')

    def test_reused_intervals_are_bounded_and_local_to_a_module(self):
        text = '''define internal fastcc i1 @"blood$leaf"(i16 noundef %arg_0) #0 {
entry_alloca:
  %p = icmp ult i16 %arg_0, 54321
  ret i1 %p
}
define hidden fastcc i1 @"blood$outer"(i16 noundef %arg_0) #0 {
entry_alloca:
  %v = call fastcc i1 @"blood$leaf"(i16 %arg_0)
  ret i1 %v
}
'''
        first = Trace(*parse(text))
        first.partition('blood$outer')
        self.assertEqual(first.partition('blood$leaf'), [(0, 1), (54321, 0)])
        other = Trace(*parse(text.replace('54321', '17')))
        other.intervals = {('unused', i): None for i in range(4096)}
        self.assertEqual(other.partition('blood$outer'), [(0, 1), (17, 0)])
        self.assertEqual(len(other.intervals), 4096)
        self.assertEqual(other.partition('blood$leaf'), [(0, 1), (17, 0)])

    def test_modular_comparisons(self):
        # Check every path of small generated predicates, including reversed
        # operands, signed spellings of large constants, and wrap at 255.
        gen = random.Random(99)
        for op, compare in COMPARE.items():
            for reverse in (True, False):
                for pivot in (0, 1, 127, 128, 255, gen.randrange(256)):
                    delta = gen.randrange(-128, 128)
                    left, right = ('%v', pivot) if not reverse else (pivot, '%v')
                    runs = trace(f'%v = sub i8 %arg_0, {delta}\n'
                                 f'%b = icmp {op} i8 {left}, {right}\nret i1 %b')
                    values = [(x - delta) % 256 for x in range(256)]
                    expected = [compare(pivot, y) if reverse else compare(y, pivot)
                                for y in values]
                    self.assertEqual(expand(runs), expected)

    def test_parallel_phi(self):
        runs = trace('''br label %loop
loop:
  %a = phi i8 [ 2, %entry_alloca ], [ %b, %loop ]
  %b = phi i8 [ 3, %entry_alloca ], [ %a, %loop ]
  %next = icmp eq i8 %a, 2
  br i1 %next, label %loop, label %done
done:
  %r = icmp ult i8 %arg_0, %b
  ret i1 %r''')
        self.assertEqual(runs, [(0, 1), (2, 0)])

    def test_unreachable_instruction_is_not_executed(self):
        self.assertEqual(trace('''br i1 false, label %trap, label %ok
trap:
  unreachable
ok:
  ret i1 true'''), [(0, 1)])

    def test_reject_rare_trap_or_effect(self):
        for effect in ('store i8 7, ptr @out', 'call void @side_effect()',
                       '%x = load volatile i8, ptr @data', 'call void @llvm.assume(i1 false)',
                       '%x = add nuw i8 255, 1', '%x = shl i8 %arg_0, 1'):
            with self.assertRaises(Unsupported):
                trace(f'''%last = icmp eq i8 %arg_0, -1
br i1 %last, label %unsafe, label %ok
unsafe:
  {effect}
  ret i1 false
ok:
  ret i1 true''')

    def test_compact_pages_and_tail(self):
        runs = [(0, 1), (17, 2), (42, 1), (9347, 0), (65535, 6), (81923, 9)]
        t = pack(32, 64, runs)
        self.assertLess(t.size, 4096)
        for i in list(range(83000)) + [2**32 - 1]:
            page = i >> t.shift
            actual = t.tail if page >= len(t.pages) else t.data[
                (t.pages[page] << t.shift) | (i & ((1 << t.shift) - 1))]
            self.assertEqual(actual, next(v for x, v in reversed(runs) if x <= i))

    def test_direct_table(self):
        t = pack(8, 1, [(0, 1), (4, 0)])
        self.assertEqual(t.data, bytes([1] * 4 + [0] * 252))
        self.assertEqual(t.pages, b'')

    def test_reject_huge_table(self):
        with self.assertRaises(Unsupported):
            pack(64, 1, [(0, 1), (2**63, 0)])
