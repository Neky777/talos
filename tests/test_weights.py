"""Profile inputs can have different frequency without rerunning a program."""
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from compiler import driver


class WeightTests(unittest.TestCase):
    def test_validate_before_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'protected'
            out.write_bytes(b'keep')
            out.chmod(0o700)
            cmd = [ROOT / 'talos', 'build', ROOT / 'examples/escape', '-o', out]
            for flags in (['--train-weight=3'], ['--train-weight=0', '--train', __file__],
                          ['--train', __file__, '--train-weight=1001'],
                          ['--train', __file__, '--train', __file__, '--train-weight=2']):
                result = subprocess.run(cmd + flags, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b'--train-weight', result.stderr)
                self.assertEqual(out.read_bytes(), b'keep')

    def test_modules_share_input_weight(self):
        with tempfile.TemporaryDirectory(prefix='multiple modules ') as tmp:
            root = Path(tmp)
            (root / 'other.profraw').touch()
            args = SimpleNamespace(train=[Path(__file__)] * 2, arg=[], timeout=1, train_weight=[1, 4])
            calls = []

            def fake(cmd, **options):
                calls.append(cmd)
                if cmd[0] == 'program':
                    for module in ('a', 'b'):
                        Path(options['env']['LLVM_PROFILE_FILE'].replace('%m', module)).touch()

            with patch.object(driver, 'run', fake):
                profile = driver.collect(args, root, root, 'program', 'profdata')
            self.assertEqual(len(calls), 3)
            self.assertEqual(calls[-1], [
                'profdata', 'merge', '-o', profile, root / 'run-0-a.profraw', root / 'run-0-b.profraw',
                f'--weighted-input=4,{root}/run-1-a.profraw', f'--weighted-input=4,{root}/run-1-b.profraw'])

    def test_weighted_executable(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'weighted'
            src = Path(tmp) / 'input with spaces'
            src.write_bytes(b'abc')
            subprocess.run([ROOT / 'talos', 'build', ROOT / 'examples/escape', '-o', exe,
                            '--train', src, '--train-weight=2'], check=True, capture_output=True)
            self.assertEqual(subprocess.check_output([exe], input=b'a b'), b'a%20b')
