"""Offline controls for the prepared-store evaluation runner."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, 'tools')
import evaluations as e


class Evaluations(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, TMPDIR=str(self.root)))
        self.store = self.root / 'prepared'
        self.store.mkdir(mode=0o700)
        (self.store / '.fixture-store').touch()
        self.db = Path('nix/var/nix/db/db.sqlite')
        (self.store / self.db).parent.mkdir(parents=True)
        (self.store / self.db).write_bytes(b'original')
        self.pin = Path('nix/store/pin')
        (self.store / self.pin).mkdir(parents=True)
        (self.store / self.pin / 'link').symlink_to(self.root / 'missing')
        self.targets = []
        self.lines = []

    def reply(self, script, *args, **kwargs):
        if script == 'test_synthetic':
            return b'"synthetic-v1"\n'
        self.assertEqual(script, 'devdsk')
        view, target = args
        self.assertEqual(view.parent, kwargs['root'])
        self.assertFalse((view / self.db).samefile(self.store / self.db))
        self.assertEqual((view / self.db).read_bytes(), b'original')
        (view / self.db).write_bytes(b'changed')
        self.assertEqual((view / self.pin / 'link').readlink(), self.root / 'missing')
        (view / self.pin).chmod(0o555)
        self.targets.append(target)
        name = {'DevDsk': 'home-manager-generation', 'stonebark': 'nixos-system-test-node-26.11.20261220.054708a',
                'iso': 'nixos-minimal-26.11.20261220.054708a-x86_64-linux.iso',
                'breezora': 'darwin-system-26.11.4748a9b'}[target]
        system = 'aarch64-darwin' if target == 'breezora' else 'x86_64-linux'
        path = '/nix/store/' + '0' * 32 + '-' + name + '.drv'
        (view / path[1:]).write_bytes(b'local')
        self.lines.append(f'{{"drvPath":"{path}","system":"{system}","target":"{target}"}}\n'.encode())
        return self.lines[-1]

    def test_views(self):
        def sequential(*args, **kwargs):
            self.assertEqual(len(list(self.root.iterdir())), 1 if args[0] == 'test_synthetic' else 2)
            return self.reply(*args, **kwargs)
        with patch.object(e, 'child', sequential):
            data = e.check(str(self.store))
        self.assertEqual(self.targets, ['DevDsk', 'stonebark', 'iso', 'breezora'])
        self.assertEqual(data, b''.join(self.lines))
        self.assertEqual(list(self.root.iterdir()), [self.store])
        self.assertEqual((self.store / self.db).read_bytes(), b'original')
        self.assertEqual(list((self.store / 'nix/store').iterdir()), [self.store / self.pin])

    def test_state_links(self):
        sidecar = self.store / self.db.parent / 'db.sqlite-wal'
        sidecar.symlink_to(self.root / 'missing')
        with patch.object(e, 'child', side_effect=AssertionError), self.assertRaises(e.Failure):
            e.check(str(self.store))

    def test_schema(self):
        for out in (b'', e.MARKER[:-1], e.MARKER * 2):
            with patch.object(e, 'child', return_value=out), self.assertRaises(e.Failure):
                e.check(str(self.store))
        self.assertEqual(list(self.root.iterdir()), [self.store])

    def test_child_status(self):
        for code, err in ((1, b''), (0, b'warning')):
            with patch.object(e, 'run_process', return_value=subprocess.CompletedProcess([], code, e.MARKER, err)), \
                    self.assertRaises(e.Failure):
                e.child('test_synthetic', root=self.root)

    def test_incomplete(self):
        def faulty(*args, **kwargs):
            data = self.reply(*args, **kwargs)
            return mutate(data)

        for mutate in (lambda x: b'', lambda x: x[:-1], lambda x: x * 2,
                       lambda x: x.replace(b'DevDsk', b'iso')):
            with patch.object(e, 'child', faulty), patch.object(e, 'emit'), self.assertRaises(e.Failure):
                e.evaluate(self.store, 'DevDsk')

    def test_partial_run(self):
        for bad in (b'', b'partial', b'{}\n', b'{}\n' * 2):
            with patch.object(e, 'child', return_value=e.MARKER), patch.object(e, 'evaluate', return_value=bad), \
                    self.assertRaises(e.Failure):
                e.check(str(self.store))

    def test_idle(self):
        with subprocess.Popen([sys.executable, '-I', '-B', '-'], stdin=subprocess.PIPE) as proc:
            with self.assertRaises(e.Failure):
                e.idle()
            proc.communicate(timeout=5)
        e.idle()

    def test_retention(self):
        for issue in (patch.object(e, 'child', side_effect=e.Failure('timeout')),
                      patch.object(e, 'idle', side_effect=[None, e.Failure('descendant')]),
                      patch.object(e.shutil, 'rmtree', side_effect=PermissionError)):
            with patch.object(e, 'child', self.reply), patch.object(e, 'emit') as report, issue, \
                    self.assertRaises((e.Failure, PermissionError)):
                e.evaluate(self.store, 'DevDsk')
            self.assertIn('retained scratch', report.call_args.args[0])
        self.assertEqual(len(list(self.root.glob('evaluation.*'))), 3)

    def test_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, '-I', '-B', 'tools/evaluations.py', tmp + '/missing'],
                                    env=dict(os.environ, TMPDIR=tmp), capture_output=True, timeout=5)
            self.assertEqual((result.returncode, result.stdout, result.stderr),
                             (1, b'', b'invalid prepared store\n'))
            self.assertEqual(os.listdir(tmp), [])


if __name__ == '__main__':
    unittest.main()
