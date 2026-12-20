"""Offline controls for the synthetic Stonebark Linux check."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, 'tools')
import linux_hosts as h


class LinuxHosts(unittest.TestCase):
    def test_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            for args in ([tmp + '/missing'], [tmp, '/nix/store/untrusted']):
                result = subprocess.run([sys.executable, '-I', '-B', 'tools/linux_hosts.py', *args],
                                        capture_output=True, timeout=10)
                self.assertEqual((result.returncode, result.stdout), (1, b''))
                self.assertIn(b'invalid prepared store' if len(args) == 1 else b'usage:', result.stderr)

    def test_hosts_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'hosts'
            path.write_bytes(b'fixture')
            self.assertEqual(h.read_hosts(path), b'fixture')
            with patch.object(Path, 'read_bytes', return_value=b'fix'), self.assertRaises(h.Failure):
                h.read_hosts(path)
            path.write_bytes(b'')
            with self.assertRaises(h.Failure):
                h.read_hosts(path)
            link = path.parent / 'alias'
            link.symlink_to(path)
            with self.assertRaises(h.Failure):
                h.read_hosts(link)

    def test_closure(self):
        root, lib = ['/nix/store/' + '0' * 32 + '-' + n for n in ('resolver', 'lib')]
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp)
            for path in (root, lib):
                (store / path[1:]).mkdir(parents=True)
            full = f'{lib}\n{root}\n'.encode()
            graph = f'{{"{root}":{{"references":["{lib}"]}},"{lib}":{{"references":[]}}}}\n'.encode()
            self.assertEqual(len(h.mounts(store, root, full, graph)), 6)
            for bad in (b'', full[:-1], full + full, *full.splitlines(True)):
                with self.assertRaises(h.Failure):
                    h.mounts(store, root, bad, graph)
            duplicate = graph.replace(b'-lib"]', f'-lib","{lib}"]'.encode())
            for bad in (graph[:-1], duplicate, graph.replace(b'-lib', b'-other', 1), graph.replace(b'references', b'x')):
                with self.assertRaises(h.Failure):
                    h.mounts(store, root, full, bad)
            for suffix in (b'-lib/..', b'e-lib'):
                with self.assertRaises(h.Failure):
                    h.mounts(store, root, full.replace(b'-lib', suffix), graph.replace(b'-lib', suffix))
            directory = store / lib[1:]
            directory.rmdir()
            directory.symlink_to(store)
            with self.assertRaises(h.Failure):
                h.mounts(store, root, full, graph)

    def test_lookups(self):
        missing = subprocess.CompletedProcess([], 2, b'', b'')
        def reply(ip, name):
            return subprocess.CompletedProcess([], 0, ip + b' ' + name + b'\n', b'')
        answers = [reply(b'192.0.2.10', name) for name in h.NAMES]
        wrong = reply(b'192.0.2.21', h.NAMES[0])
        with self.assertRaises(h.BackendAnswer):
            h.answer(wrong, h.NAMES[0])
        with patch.object(h, 'run_process', side_effect=[missing, wrong, *answers]) as run:
            h.lookups([], '/resolver', b'fixture')
            self.assertEqual(run.call_count, 5)
            for call in run.call_args_list:
                self.assertIn('--unshare-net', call.args)
                self.assertEqual(call.args[-4:-1], ('-s', 'files', 'hosts'))
                self.assertEqual(call.kwargs['env'], {})
                self.assertEqual(call.kwargs['timeout'], 5)
        with patch.object(h, 'run_process', side_effect=[missing, wrong, wrong]), \
                self.assertRaisesRegex(h.Failure, 'unexpected answer for budget.example.invalid'):
            h.lookups([], '/resolver', b'192.0.2.21 budget.example.invalid\n')
        for bad in ([wrong], [missing, *answers], [missing, reply(b'192.0.2.22', h.NAMES[0])], [OSError('launch')],
                    [subprocess.CompletedProcess([], 2, b'', b'warning')],
                    [subprocess.CompletedProcess([], 2, b'partial', b'')], [h.Failure('timeout')]):
            with patch.object(h, 'run_process', side_effect=bad), self.assertRaises((h.Failure, OSError)):
                h.lookups([], '/resolver', b'fixture')

    def test_answers(self):
        name = b'budget.example.invalid'
        good = b'192.0.2.10      ' + name + b'\n'
        wrong = good.replace(b'.10 ', b'.21 ')
        for code, out, err, valid in ((0, good, b'', True), (0, wrong, b'', False),
                                     (0, good * 2, b'', False), (0, good[:-1], b'', False),
                                     (0, good, b'warning', False), (1, good, b'', False),
                                     (0, good.replace(b'budget', b'files'), b'', False)):
            result = subprocess.CompletedProcess([], code, out, err)
            if valid:
                h.answer(result, name)
            else:
                with self.assertRaises(h.Failure):
                    h.answer(result, name)


if __name__ == '__main__':
    unittest.main()
