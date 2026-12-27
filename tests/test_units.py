import re
import unittest
from unittest.mock import Mock

from compiler.loops import FUNCTION
from compiler.units import edit, matches


class UnitTests(unittest.TestCase):
    def test_read_once_commit_only_changes(self):
        first, second = Mock(), Mock()
        first.read_text.return_value = 'one'
        second.read_text.return_value = 'two'
        with edit(iter([first, second])) as units:
            self.assertEqual(list(units.values()), ['one', 'two'])
            units[first] += '!'
            units[first] += '!'
        first.read_text.assert_called_once_with()
        second.read_text.assert_called_once_with()
        first.write_text.assert_called_once_with('one!!')
        second.write_text.assert_not_called()

    def test_failed_pass_does_not_persist_partial_edits(self):
        path = Mock()
        with self.assertRaises(ValueError):
            with edit([path]) as units:
                units[path] = 'incomplete'
                raise ValueError('rejected')
        path.write_text.assert_not_called()

    def test_literal_prefilter_respects_anchors_and_definition_end(self):
        start = 'define hidden fastcc i32 @blood$example(i32 %arg_0) {\n'
        text = ('; ' + start + '}\n' + start + 'entry:\n  ; }\n  ret i32 0\n}\n'
                + start + '}\n' + start + '  ret i32 0\n')
        expected = [m.groups() for m in FUNCTION.finditer(text)]
        self.assertEqual([m.groups() for m in matches(FUNCTION, 'define ', text)], expected)
        self.assertEqual([body for _, body in expected], ['entry:\n  ; }\n  ret i32 0\n', ''])
        anchor = re.compile(r'^declare [^\n]+$', re.M)
        text = 'declare a\n; declare b\n  declare c\ndeclare d'
        self.assertEqual([m[0] for m in matches(anchor, 'declare ', text)], ['declare a', 'declare d'])
