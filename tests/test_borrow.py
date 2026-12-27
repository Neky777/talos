"""Guard the two supported ICHOR code shapes in the differential check."""
import unittest

from tests.check_ichor import single_borrow


SITE = '  %v = call fastcc { ptr, i64 } @blood$std.Vec.view_of_mut_123(ptr %arg_0)'
MODEL = f'''entry_alloca:
  br label %borrow
borrow:
{SITE}
  br label %loop
loop:
  br i1 %again, label %loop, label %done
done:
  ret i64 0
'''


class BorrowTests(unittest.TestCase):
    def test_single_borrow(self):
        self.assertTrue(single_borrow(MODEL))

    def test_reject_unproven_borrow(self):
        for ir in (
            MODEL.replace(SITE, ''),
            MODEL.replace(SITE, SITE + '\n' + SITE.replace('%v', '%v2')),
            MODEL.replace('%arg_0', '%arg_1'),
            MODEL.replace('loop:\n', 'loop:\n  %p = call ptr @__blood_buf_cow_t_1(ptr %arg_0)\n'),
            MODEL.replace('label %loop,', 'label %borrow,'),
            MODEL.replace('br label %borrow', 'br i1 %skip, label %done, label %borrow'),
            MODEL.replace('br label %borrow', 'br label %loop'),
            MODEL.replace('ret i64 0', 'unreachable'),
        ):
            with self.subTest(ir=ir):
                self.assertFalse(single_borrow(ir))
