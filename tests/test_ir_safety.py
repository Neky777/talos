"""Regression cases for names and instruction boundaries in Blood IR."""
import unittest
from unittest.mock import patch

from compiler import specialize, tables


def classifier(last=12):
    # Six thresholds suffice to trigger lowering. A large last one needs pages.
    lines = ['define hidden fastcc i1 @"blood$f"(i16 noundef %arg_0) {', 'entry_alloca:']
    result = 'false'
    for i, pivot in enumerate((2, 4, 6, 8, 10, last)):
        lines.append(f'  %c{i} = icmp ult i16 %arg_0, {pivot}')
        lines.append(f'  %r{i} = xor i1 {result}, %c{i}')
        result = f'%r{i}'
    return '\n'.join(lines + [f'  ret i1 {result}', '}', ''])


class TableSafetyTests(unittest.TestCase):
    def test_existing_data_or_pages(self):
        for last, symbol in [(12, '@.talos.blood$f.data = private constant i8 1'),
                             (12, 'declare void @".talos.blood$f.data"()'),
                             (6144, '@".talos.blood$f.pages" = external global i8')]:
            with self.subTest(symbol=symbol):
                ir = symbol + '\n' + classifier(last)
                units = {'a': ir}
                self.assertEqual(tables.rewrite_units(ir, units), {})
                self.assertEqual(units['a'], ir)

    def test_reserve_only_emitted_names(self):
        for last in (12, 6144):
            ir = classifier(last)
            prefix = '@.talos.blood$f.pages = private constant i8 1\n' if last == 12 else ''
            units = {'a': prefix + ir, 'b': ir.replace('hidden', 'available_externally')}
            self.assertIn('blood$f', tables.rewrite_units(ir, units))
            for text in units.values():
                self.assertIn('@.talos.blood$f.data = private unnamed_addr', text)
                self.assertEqual('@.talos.blood$f.pages = private unnamed_addr' in text, last > 4096)


NAME = 'blood$choose$' + 'a' * 32
CLONE = NAME + '.const0_true'
CALL = f'call fastcc i8 @{NAME}(i1 true)'
DECL = f'declare hidden fastcc i8 @{NAME}(i1 noundef) #1\n'
ATTRS = 'attributes #1 = { nounwind }\n'
BODY = '''entry_alloca:
  %slot_0 = alloca i8, align 1
  %arg_0-copy = zext i1 %arg_0 to i8 ; keep %arg_0
  store i8 %arg_0-copy, ptr %slot_0, align 1
  br label %bb_0
bb_0:
  %x = load i8, ptr %slot_0, align 1
  br i1 %arg_0, label %yes, label %no
yes:
  %"%arg_0" = add i8 %x, 1
  br label %done
no:
  %y = sub i8 %x, 1
  br label %done
done:
  %res = phi i8 [ %"%arg_0", %yes ], [ %y, %no ]
  %out = add i8 %res, 1
  ret i8 %out
}
'''


def callee(linkage='hidden', name=NAME):
    return f'define {linkage} fastcc i8 @{name}(i1 noundef %arg_0) #1 {{\n' + BODY


def caller(call=CALL):
    return f'define i8 @run(i1 %flag) {{\n  %r = {call}\n  ret i8 %r\n}}\n'


class SpecializationSafetyTests(unittest.TestCase):
    def reject(self, **units):
        before = units.copy()
        self.assertEqual(specialize.rewrite_units(units), [])
        self.assertEqual(units, before)

    def test_internal_stays_in_its_module(self):
        remote = DECL + caller() + ATTRS
        local = callee('internal')
        self.reject(a=local + ATTRS, b=remote)
        units = {'a': local + caller() + ATTRS, 'b': remote}
        self.assertEqual(specialize.rewrite_units(units), [('choose', 0, 'true', 1)])
        self.assertEqual(units['b'], remote)
        self.assertIn(f'define internal fastcc i8 @{CLONE}(', units['a'])
        self.assertIn('%arg_0-copy = zext i1 true to i8 ; keep %arg_0', units['a'])
        self.assertEqual(units['a'].count('%"%arg_0" = add'), 2)

    def test_hidden_across_modules_preserves_quotes_and_attributes(self):
        units = {'a': callee(name=f'"{NAME}"') + ATTRS,
                 'b': DECL + caller('tail ' + CALL) + ATTRS}
        self.assertEqual(specialize.rewrite_units(units), [('choose', 0, 'true', 1)])
        self.assertIn(f'@"{CLONE}"(i1 noundef %arg_0) #1 {{', units['a'])
        self.assertIn(DECL.replace(NAME, CLONE), units['b'])
        self.assertIn('tail ' + CALL.replace(NAME, CLONE), units['b'])
        self.reject(**units)

    def test_duplicate_definition_and_occupied_clone(self):
        ir = callee() + caller() + ATTRS
        self.reject(a=ir, b=callee('internal', f'"{NAME}"') + ATTRS)
        for occupied in [f'@{CLONE} = global i8 0', f'declare void @"{CLONE}"()',
                         f'@"{NAME}\\2Econst0_true" = external global i8']:
            with self.subTest(occupied=occupied):
                self.reject(a=ir, b=occupied + '\n')

    def test_occupied_name_leaves_budget_for_next_clone(self):
        second = caller(CALL.replace('true', 'false')).replace('@run', '@other')
        units = {'a': f'@{CLONE} = global i8 0\n' + callee() + caller() + second + ATTRS}
        with patch.object(specialize, 'COST_LIMIT', BODY.count('\n') - 1):
            self.assertEqual(specialize.rewrite_units(units), [('choose', 0, 'false', 1)])
        self.assertIn(CALL, units['a'])
        self.assertIn(f'@{NAME}.const0_false(i1 false)', units['a'])

    def test_literals_comments_and_dynamic_arguments(self):
        data = f'@msg = private constant [{len(CALL)} x i8] c"{CALL}"\n; {CALL}\n'
        dynamic = CALL.replace('true', '%flag') + ' ; ' + CALL
        self.reject(a=data + callee() + caller(dynamic) + ATTRS)
        units = {'a': data + callee() + caller(CALL + ' ; ' + CALL) + ATTRS}
        self.assertEqual(specialize.rewrite_units(units), [('choose', 0, 'true', 1)])
        self.assertTrue(units['a'].startswith(data))
        self.assertIn(CALL.replace(NAME, CLONE) + ' ; ' + CALL, units['a'])
