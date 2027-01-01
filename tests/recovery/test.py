"""Run with the standalone pinned runner path, never a private input."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

RUNNER = sys.argv.pop(1)


class Recovery(unittest.TestCase):
    def test_private_copy_not_an_input(self):
        with tempfile.TemporaryDirectory() as work:
            link = Path(work, 'link')
            link.symlink_to(work)
            result = subprocess.run([RUNNER, '--copy'], env={'TMPDIR': str(link)},
                                    capture_output=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b'synthetic fixtures only', result.stderr)

    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as work:
            result = subprocess.run([RUNNER, '--self-test'], env={'TMPDIR': work},
                                    capture_output=True, timeout=600)
            self.assertEqual(result.returncode, 0, result.stderr[:300])
            self.assertIn(b'PASS rejected wrong receipt', result.stdout)
            self.assertIn(b'PASS restored DAV canary', result.stdout)
            self.assertIn(b'PASS disposable login and access denial', result.stdout)
            self.assertEqual(list(Path(work).iterdir()), [])


if __name__ == '__main__':
    unittest.main()
