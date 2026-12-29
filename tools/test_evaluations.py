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
import m1_common
from diagnostics import detail, record, step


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

    def test_no_consumer_at_swept_scratch_root(self):
        cache = self.root / 'cache'
        cache.mkdir(mode=0o700)
        self.store.rename(cache / 'scratch')
        with patch.dict(os.environ, TMPDIR=str(cache)), self.assertRaises(e.Failure):
            e.devdsk.prepared(str(cache / 'scratch'))

    def test_no_consumers_in_swept_scratch(self):
        swept = self.root / 'cache/scratch/job'
        swept.mkdir(parents=True, mode=0o700)
        self.store.rename(swept / 'prepared')
        with patch.dict(os.environ, TMPDIR=str(swept)), self.assertRaises(e.Failure):
            e.devdsk.prepared(str(swept / 'prepared'))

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

    def test_exact_record(self):
        wire = b'M1D1 iso verify exit invalid\n'
        for script, args, code, out, err, accepted in [
            ('devdsk', (self.store, 'iso'), 1, b'', wire, True),
            ('evaluations', (), 1, b'', wire, True),
            ('linux_hosts', (), 1, b'', wire, False),
            ('prepare', (), 1, b'', wire, False),
            ('devdsk', (self.store, 'DevDsk'), 1, b'', wire, False),
            ('evaluations', (), 0, b'', wire, False),
            ('evaluations', (), 1, b'partial', wire, False),
            ('evaluations', (), 73, b'', wire, False),
            *(('evaluations', (), 1, b'', f'M1D1 iso verify {reason} -\n'.encode(), False)
              for reason in ('exit', 'signal', 'stderr')),
            *(('evaluations', (), 1, b'', bad, False) for bad in (
                wire * 2, wire[:-1], wire + b'\x1b[0m::error::CANARY', b'x' * 65536,
                wire.replace(b'iso', b'CANARY'), wire.replace(b'verify', b'build'),
                wire.replace(b'exit', b'ok'), wire.replace(b'exit', b'launch'), wire.replace(b' ', b'\t'), b'\xff' + wire)),
        ]:
            with self.subTest(script=script, code=code), patch.object(e, 'run_process', return_value=
                    subprocess.CompletedProcess([], code, out, err)):
                with self.assertRaises(e.Failure) as raised:
                    e.child(script, *args, root=self.root)
                self.assertEqual(raised.exception.operation, 'verify' if accepted else script)
                self.assertNotIn('CANARY', str(raised.exception))

    def test_raw_tool_cannot_supply_a_record(self):
        with patch.dict(os.environ, M1_CHILD='1'), self.assertRaises(e.Failure) as raised, step('import'):
            m1_common.capture(sys.executable, '-I', '-B', '-c', 'import sys; sys.exit("M1D1 - verify-pins signal -")')
        self.assertEqual(record(raised.exception), 'M1D1 - import exit -')

    def test_launch_and_timeout(self):
        for cmd, reason in [(['/missing/CANARY'], 'launch'),
                            ([sys.executable, '-I', '-c', 'import time; time.sleep(2)'], 'timeout')]:
            with self.assertRaises(e.Failure) as raised:
                e.run_process(*cmd, timeout=0.1)
            self.assertEqual(raised.exception.reason, reason)

    def test_process_close(self):
        with patch.object(subprocess, 'Popen') as launch, patch.dict(os.environ, M1_CHILD='1'):
            proc = launch.return_value
            proc.__exit__.side_effect = OSError
            for code, err, reason in [(17, b'', 'exit'), (-15, b'CANARY', 'signal'),
                                      (0, b'CANARY', 'stderr'), (0, b'', 'io')]:
                proc.returncode = code
                proc.communicate.return_value = b'', err
                with self.subTest(code=code, reason=reason):
                    with self.assertRaises((e.Failure, OSError)) as raised, step('dependencies', 'stonebark-hosts'):
                        m1_common.capture('fixture', env={})
                    self.assertEqual(record(detail(raised.exception)), f'M1D1 stonebark-hosts dependencies {reason} -')

            proc.returncode = 1
            proc.communicate.return_value = b'', b'M1D1 iso verify exit invalid\n'
            with self.assertRaises((e.Failure, OSError)) as raised:
                e.child('devdsk', self.store, 'iso', root=self.root)
            self.assertEqual(record(detail(raised.exception)), 'M1D1 iso verify exit invalid')

            proc.returncode = 0
            for out, reason in [(b'bad', 'invalid'), (b'', 'io')]:
                proc.communicate.return_value = out, b''
                with self.assertRaises((e.Failure, OSError)) as raised:
                    e.child('prepare', self.store, root=self.root)
                self.assertEqual(record(detail(raised.exception)), 'M1D1 - prepare io -')
                with patch.object(e, 'child') as child, self.assertRaises((e.Failure, OSError)) as raised:
                    e.evaluate(self.store, 'iso')
                self.assertEqual(record(detail(raised.exception)), f'M1D1 iso copy {reason} -')
                child.assert_not_called()

            for out, expected in [(b'bad', 'schema invalid'), (e.MARKER, 'test_synthetic io')]:
                proc.communicate.return_value = out, b''
                with patch.object(e, 'subreaper'), patch.object(e, 'evaluate') as evaluate, \
                        self.assertRaises((e.Failure, OSError)) as raised:
                    e.check(str(self.store))
                self.assertEqual(record(detail(raised.exception)), f'M1D1 - {expected} -')
                evaluate.assert_not_called()

    def test_copy_failure_survives_reporting_error(self):
        bad = subprocess.CompletedProcess([], 0, b'', b'CANARY')
        with patch.object(e, 'run_process', return_value=bad), patch.object(e, 'emit', side_effect=OSError), \
                self.assertRaises(e.Failure) as raised:
            e.evaluate(self.store, 'iso')
        self.assertEqual((raised.exception.operation, raised.exception.reason), ('copy', 'stderr'))


if __name__ == '__main__':
    unittest.main()
