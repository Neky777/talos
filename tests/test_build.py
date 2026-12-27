"""Smoke tests using the same public entry point as a user."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from urllib.parse import quote_from_bytes

ROOT = Path(__file__).resolve().parents[1]


class BuildTests(unittest.TestCase):
    def test_standalone_cli(self):
        data = bytes(range(256)) * 257
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'with spaces'
            cmd = [ROOT / 'talos', 'build', ROOT / 'examples/escape', '-o', exe]
            built = subprocess.run(cmd, cwd=tmp, capture_output=True, check=True)
            self.assertIn(b'escape_escape.unreserved', built.stdout)
            result = subprocess.check_output([exe], input=data)
            self.assertEqual(result, quote_from_bytes(data, safe='').encode())

            # A failed tool invocation must not destroy the existing executable.
            before = exe.read_bytes()
            failure = subprocess.run(cmd + ['--blood', '/usr/bin/false'], capture_output=True)
            self.assertNotEqual(failure.returncode, 0)
            self.assertEqual(exe.read_bytes(), before)

    def test_protect_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'main.blood'
            src.write_text('source text')
            cmd = [ROOT / 'talos', 'build', ROOT / 'examples/escape', '-o', src]
            failure = subprocess.run(cmd, capture_output=True)
            self.assertNotEqual(failure.returncode, 0)
            self.assertEqual(src.read_text(), 'source text')
