"""Exercise the offline projection after provisioning tools from a trusted checkout."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, 'tools')
import sources


SCRIPT = Path('tools/sources.py').absolute()
EXPECTED = 'dea61671deb77a0e695a913221c1ac494327d25ba558b3c2eb293b7604665c23'


class Sources(unittest.TestCase):
    def project(self, **kwargs):
        return subprocess.run([sys.executable, '-I', '-B', SCRIPT], capture_output=True,
                              timeout=30, **kwargs)

    def test_lock_boundary(self):
        def rejected(message):
            result = self.project(cwd=root)
            self.assertEqual((result.returncode, result.stdout, result.stderr), (1, b'', message))

        with tempfile.TemporaryDirectory() as root:
            lock = Path(root) / 'flake.lock'
            rejected(b'expected a direct regular flake.lock\n')
            lock.symlink_to(Path('flake.lock').absolute())
            rejected(b'expected a direct regular flake.lock\n')
            lock.unlink()
            for raw in (b'not-json-canary', b'{"canary": true}'):
                lock.write_bytes(raw)
                rejected(b'unreviewed flake.lock\n')

    def test_unpinned_tool(self):
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / 'nix-store').symlink_to(sys.executable)
            result = self.project(env=dict(PATH=root, HOME=root, TMPDIR=root))
            self.assertEqual((result.returncode, result.stdout, result.stderr),
                             (1, b'', b'expected pinned nix-store\n'))

    def test_tool_boundary(self):
        path = b'/nix/store/' + b'0' * 32 + b'-source\n'
        for code, out, err in ((1, path, b''), (0, path, b'canary'), (0, b'', b''),
                               (0, path[:-1], b''), (0, path + b'\n', b''), (0, b'\xff', b'')):
            with self.subTest(code=code, out=out, err=err):
                result = subprocess.CompletedProcess([], code, out, err)
                with patch.object(sources, 'run_process', return_value=result) as run:
                    with self.assertRaisesRegex(sources.Failure, '^invalid fixed path$') as raised:
                        sources.project()
                    self.assertEqual(raised.exception.reason, 'exit' if code else 'stderr' if err else 'invalid')
                    run.assert_called_once()
                    args, kwargs = run.call_args
                    self.assertEqual(args[1:6], ('--store', 'dummy://', '--print-fixed-path',
                                                 '--recursive', 'sha256'))
                    self.assertEqual(set(kwargs['env']), {'HOME', 'NIX_CONF_DIR'})

    def test_fixed_path_close(self):
        with patch.object(subprocess, 'Popen') as launch:
            proc = launch.return_value
            proc.returncode = 0
            proc.communicate.return_value = b'bad', b''
            proc.__exit__.side_effect = OSError
            with self.assertRaisesRegex(sources.Failure, '^invalid fixed path$'):
                sources.project()
            launch.assert_called_once()

    def test_wrong_graph(self):
        # Valid tool output, but not the reviewed graph.
        with patch.object(sources, 'KEYS', sources.KEYS[::-1]):
            with self.assertRaisesRegex(sources.Failure, '^unexpected public graph$'):
                sources.project()

    def test_exact_projection(self):
        result = self.project()
        self.assertEqual((result.returncode, result.stderr), (0, b''))
        self.assertEqual(hashlib.sha256(result.stdout).hexdigest(), EXPECTED)
        graph = json.loads(result.stdout)
        self.assertEqual(len(graph['nodes']), 16)
        self.assertEqual(len(graph['root']), 9)
        self.assertEqual(graph['nodes']['NixVirt']['repo'], 'AshleyYakeley/NixVirt')
        self.assertNotIn(b'env-secrets', result.stdout)


if __name__ == '__main__':
    unittest.main()
