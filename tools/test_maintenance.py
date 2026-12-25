"""Offline controls for the public release dry run."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, 'tools')
import maintenance as m
import sources


class Maintenance(unittest.TestCase):
    def test_inventory(self):
        seen = []

        def lookup(*args, env, timeout):
            seen.append(args[-1])
            self.assertNotIn('GH_TOKEN', env)
            self.assertEqual(env['GIT_TERMINAL_PROMPT'], '0')
            return subprocess.CompletedProcess(args, 0, b'a' * 40 + b'\t' + args[-1].encode() + b'\n', b'')

        with patch.object(m, 'run_process', side_effect=lookup):
            report = m.plan([])
        self.assertEqual(set(report), {'nixpkgs', 'home-manager', 'nix-darwin'})
        self.assertEqual(seen, ['refs/heads/release-26.11'] * 2 + ['refs/heads/nix-darwin-26.11'])
        self.assertEqual(report['nixpkgs']['head'], 'a' * 40)
        self.assertNotIn('env-secrets', json.dumps(report))

    def test_candidate(self):
        raw = Path('flake.lock').read_bytes()
        lock = json.loads(raw)
        key = lock['nodes']['root']['inputs']['nixpkgs']
        pin = lock['nodes'][key]['locked']
        rev = 'a' * 40
        pin.update(rev=rev, lastModified=pin['lastModified'] + 1)
        data = dict(locked={k: v for k, v in pin.items() if k != 'narHash'}, hash=pin['narHash'])
        reply = subprocess.CompletedProcess([], 0, json.dumps(data).encode(), b'')
        with patch.object(m, 'latest', return_value=rev), patch.object(m, 'run_process', return_value=reply) as fetch:
            result = m.plan(['--candidate', 'nixpkgs', rev])
        self.assertEqual(fetch.call_args.args[-1], 'github:NixOS/nixpkgs/' + rev)
        self.assertEqual(result['locked'], pin)
        expected = (json.dumps(lock, indent=2) + '\n').encode()
        self.assertEqual(result['lock'], hashlib.sha256(expected).hexdigest())
        self.assertNotEqual(result['graph'], sources.GRAPH)
        with patch.object(Path, 'read_bytes', return_value=expected), \
                patch.object(sources, 'LOCK', result['lock']), patch.object(sources, 'GRAPH', result['graph']):
            self.assertEqual(json.loads(sources.project())['nodes'][key]['rev'], rev)
        self.assertEqual(Path('flake.lock').read_bytes(), raw)
        self.assertNotIn('env-secrets', json.dumps(result))

    def test_refuse_untrusted_inputs_before_network(self):
        with patch.object(m, 'run_process') as launch:
            for name, rev in [('env-secrets', 'a' * 40), ('nixpkgs', 'main'), ('hardware', 'b' * 40)]:
                with self.assertRaises(m.Failure):
                    m.plan(['--candidate', name, rev])
            with patch.object(Path, 'read_bytes', return_value=b'untrusted'):
                with self.assertRaisesRegex(m.Failure, 'unreviewed'):
                    m.plan([])
            launch.assert_not_called()

    def test_bad_head(self):
        reply = subprocess.CompletedProcess([], 0, b'a' * 40 + b'\trefs/heads/other\n', b'')
        with patch.object(m, 'run_process', return_value=reply):
            with self.assertRaisesRegex(m.Failure, 'cannot verify'):
                m.plan([])
        with patch.object(m, 'latest', return_value='b' * 40), patch.object(m, 'run_process') as fetch:
            with self.assertRaisesRegex(m.Failure, 'head changed'):
                m.plan(['--candidate', 'nixpkgs', 'a' * 40])
            fetch.assert_not_called()

    def test_reject_ambiguous_prefetch(self):
        reply = subprocess.CompletedProcess([], 0, b'{"locked":{},"locked":{}}', b'')
        with patch.object(m, 'latest', return_value='a' * 40), patch.object(m, 'run_process', return_value=reply):
            with self.assertRaisesRegex(m.Failure, 'duplicate'):
                m.plan(['--candidate', 'nixpkgs', 'a' * 40])


if __name__ == '__main__':
    unittest.main()
