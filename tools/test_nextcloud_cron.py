"""Offline Stonebark scheduler checks; never call Podman or systemd."""

import contextlib
import fcntl
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import ANY, patch

sys.path.insert(0, 'hosts/stonebark')
import nextcloud_cron as cron
import restic

ACTIVE = b'active\n'
READY = b'{"installed":true,"maintenance":false,"needsDbUpgrade":false,"extra":"CANARY"}'
ID = '0123456789abcdef' * 4
RUNNING = f'{ID} true\n'.encode()
PHP = ['podman', 'exec', '--user', 'www-data', '--workdir', '/var/www/html',
       ID, 'php', '-d', 'apc.enable_cli=1']


class MarkerPath(unittest.TestCase):
    def test_shared_path_outside_service_runtime_directories(self):
        self.assertEqual(cron.INFLIGHT, Path('/run/stonebark-nextcloud-cron.inflight'))
        self.assertEqual(restic.INFLIGHT, cron.INFLIGHT)


class Command(unittest.TestCase):
    python = [sys.executable, '-IB', '-c']

    def test_limit_before_eof(self):
        emit = 'import sys, time; sys.stdout.buffer.write(b" " * 16384); sys.stdout.flush()'
        self.assertEqual(cron.run([*self.python, emit]), b' ' * 16384)
        with patch.object(cron, 'PROBE_TIMEOUT', 0.5), self.assertRaises(ValueError):
            cron.run([*self.python, emit + '; print("!", end="", flush=True); time.sleep(2)'])

    def test_hangs_during_read_and_after_eof_and_in_writer(self):
        with patch.multiple(cron, PROBE_TIMEOUT=0.25, WRITER_TIMEOUT=0.25):
            for output, code in ((subprocess.PIPE, 'print("x", flush=True)'),
                                 (subprocess.PIPE, 'import os; os.close(1)'),
                                 (subprocess.DEVNULL, 'pass')):
                with self.subTest(code=code), self.assertRaises(subprocess.TimeoutExpired):
                    cron.run([*self.python, code + '; import time; time.sleep(1)'], output)

    def test_output_routing_and_nonzero_exit(self):
        for output in (subprocess.PIPE, subprocess.DEVNULL):
            with patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as popen:
                with self.assertRaises(subprocess.CalledProcessError):
                    cron.run([*self.python, 'raise SystemExit(1)'], output)
                self.assertEqual(popen.call_args.kwargs['stdout'], output)
                self.assertEqual(popen.call_args.kwargs['stderr'], subprocess.DEVNULL)


class Scheduler(unittest.TestCase):
    def setUp(self):
        self.assertEqual(Path(cron.ROOT), restic.SOURCES['nextcloud'][1].parent)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(cron, 'ROOT', self.root))
        self.marker = self.root / 'cron.inflight'
        for module in (cron, restic):
            self.enterContext(patch.object(module, 'INFLIGHT', self.marker))
        self.enterContext(patch.object(subprocess, 'Popen', side_effect=AssertionError('live command')))
        self.run = self.enterContext(patch.object(cron, 'run', autospec=True))

    def check(self, code, *replies):
        self.run.reset_mock()
        self.run.side_effect = replies
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(cron.main(), code)
        self.assertNotIn('CANARY', out.getvalue())
        self.assertEqual(self.run.call_count, len(replies))

    def test_ready(self):
        self.check(0, ACTIVE, RUNNING, READY, b'CANARY')
        self.assertEqual([call.args[0] for call in self.run.call_args_list], [
            ['systemctl', 'show', '-p', 'ActiveState', '--value', 'podman-nextcloud.service'],
            ['podman', 'container', 'inspect', '--format', '{{.ID}} {{.State.Running}}', 'nextcloud'],
            [*PHP, 'occ', 'status', '--output=json'],
            [*PHP, '-f', '/var/www/html/cron.php'],
        ])
        self.assertEqual(self.run.call_args.args[1], subprocess.DEVNULL)

    def test_skip(self):
        for state in (b'inactive', b'activating', b'deactivating'):
            self.check(0, state)
        self.check(0, ACTIVE, RUNNING.replace(b'true', b'false'))
        for field in (b'maintenance', b'needsDbUpgrade'):
            self.check(0, ACTIVE, RUNNING, READY.replace(field + b'":false', field + b'":true'))
            self.assertFalse(self.marker.exists())

    def test_fail_closed(self):
        for state in (b'failed', b'', b'CANARY'):
            self.check(1, state)
        for result in (RUNNING[1:], b'0' + RUNNING, b'z' + RUNNING[1:], RUNNING * 2,
                       RUNNING.replace(b'true', b'unknown')):
            self.check(1, ACTIVE, result)
        for body in (b'CANARY', b'[]', b'{}', READY.replace(b'true', b'false'),
                     READY.replace(b'true', b'1'), READY.replace(b'false', b'0'),
                     READY.replace(b'false', b'true', 1).replace(b'needsDbUpgrade', b'missing'),
                     b'{"installed":false,' + READY[1:], b'{"bad":NaN,' + READY[1:]):
            self.check(1, ACTIVE, RUNNING, body)
            self.assertFalse(self.marker.exists())

    def test_command_error_is_not_maintenance(self):
        for prefix in ([], [ACTIVE]):
            self.check(1, *prefix, subprocess.CalledProcessError(1, 'CANARY', output=READY))
            self.check(1, *prefix, OSError('CANARY'))
            self.check(1, *prefix, subprocess.TimeoutExpired('CANARY', 1))
            self.assertFalse(self.marker.exists())

    def test_unconfirmed_status_blocks_next_tick_and_backup(self):
        for error in (ValueError('overflow'), subprocess.TimeoutExpired('CANARY', 1, output=READY),
                      subprocess.CalledProcessError(1, 'CANARY', output=READY), OSError('CANARY')):
            with self.subTest(error=type(error).__name__):
                self.check(1, ACTIVE, RUNNING, error)
                self.assertTrue(self.marker.is_file())
                self.assert_blocked()
                self.marker.unlink()

    def test_interrupted_status_blocks_next_tick_and_backup(self):
        with self.assertRaises(KeyboardInterrupt):
            self.check(1, ACTIVE, RUNNING, KeyboardInterrupt())
        self.assertTrue(self.marker.is_file())
        self.assert_blocked()

    def test_writer_timeout_blocks_retries(self):
        self.check(1, ACTIVE, RUNNING, READY, subprocess.TimeoutExpired('CANARY', 1))
        self.assertTrue(self.marker.is_file())
        self.assert_blocked()

    def assert_blocked(self):
        self.run.reset_mock()
        self.run.side_effect = AssertionError('unexpected command while blocked')
        with (
            self.subTest(operation='backup'),
            patch.multiple(restic, STATE=self.root, RUNTIME=self.root, STAGE=self.root / 'capture',
                           SOURCES={'nextcloud': ('unit', self.root / 'html')}),
            patch.object(restic, 'capture') as capture,
        ):
            with self.assertRaises((OSError, RuntimeError)):
                restic.prepare()
            capture.assert_not_called()
        with self.subTest(operation='tick'), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cron.main(), 1)
        self.run.assert_not_called()

    def test_interrupted_writer_blocks_next_tick_and_backup(self):
        with self.assertRaises(KeyboardInterrupt):
            self.check(1, ACTIVE, RUNNING, READY, KeyboardInterrupt())
        self.assertTrue(self.marker.is_file())
        self.assert_blocked()
        self.assertTrue(self.marker.is_file())

    def test_replacement_does_not_redirect_writer(self):
        # The inspected ID disappears after status; the name would still work.
        replies = iter([ACTIVE, RUNNING, READY])

        def fake(cmd, *args):
            if cmd[-1] == '/var/www/html/cron.php':
                if ID in cmd:
                    raise subprocess.CalledProcessError(125, cmd)
                return b''
            return next(replies)

        self.run.side_effect = fake
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cron.main(), 1)
        self.assertTrue(self.marker.is_file())
        self.assert_blocked()

    def test_nonzero_writer_blocks_retries(self):
        self.check(1, ACTIVE, RUNNING, READY, subprocess.CalledProcessError(1, 'CANARY', output=READY))
        self.assertTrue(self.marker.is_file())
        self.assert_blocked()

    def test_writer_os_error_blocks_retries(self):
        self.check(1, ACTIVE, RUNNING, READY, OSError('CANARY'))
        self.assertTrue(self.marker.is_file())
        self.assert_blocked()

    def test_dangling_marker_blocks_retries(self):
        self.marker.symlink_to(self.root / 'missing')
        self.assert_blocked()
        self.assertTrue(self.marker.is_symlink())

    def test_marker_stat_error_blocks_retries(self):
        self.marker.touch()
        invalid = self.marker / 'child'
        with patch.object(cron, 'INFLIGHT', invalid), patch.object(restic, 'INFLIGHT', invalid):
            self.assert_blocked()

    def test_marker_created_exclusively_before_status(self):
        def fake(cmd, *args):
            if cmd[0] == 'systemctl':
                return ACTIVE
            if cmd[1] == 'container':
                self.marker.touch(exist_ok=False)
                return RUNNING
            return READY

        self.run.side_effect = fake
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cron.main(), 1)
        self.assertEqual(self.run.call_count, 2)
        self.assertTrue(self.marker.is_file())

    def test_replaced_marker_is_never_cleared(self):
        skip = READY.replace(b'false', b'true', 1)
        for prefix, result in (([], b'{}'), ([], skip), ([], READY), ([READY], b'')):
            with self.subTest(result=result):
                self.run.reset_mock()
                replies = iter([ACTIVE, RUNNING, *prefix])

                def fake(cmd, *args):
                    reply = next(replies, None)
                    if reply is not None:
                        return reply
                    self.marker.unlink(missing_ok=True)
                    self.marker.write_bytes(b'other')
                    return result

                self.run.side_effect = fake
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(cron.main(), 1)
                self.assertEqual(self.run.call_count, 3 + len(prefix))
                self.assertEqual(self.marker.read_bytes(), b'other')
            self.marker.unlink(missing_ok=True)

    def test_writer_holds_lock_through_php(self):
        probe = os.open(self.root, os.O_DIRECTORY)
        self.addCleanup(os.close, probe)
        replies = iter([ACTIVE, RUNNING, READY, b''])
        markers = []

        def fake(cmd, *args):
            with self.assertRaises(BlockingIOError):
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(self.marker.is_file(), cmd[:2] == ['podman', 'exec'])
            if self.marker.is_file():
                markers.append(self.marker.stat().st_ino)
            return next(replies)

        self.run.side_effect = fake
        self.assertEqual(cron.main(), 0)
        self.assertEqual(markers, [markers[0], markers[0]])
        self.assertFalse(self.marker.exists())
        fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_prepare_drains_before_stop_and_excludes_ticks(self):
        unit = 'podman-nextcloud.service'
        src = self.root / 'html'
        src.mkdir()
        (src / 'item').touch()
        with (
            patch.multiple(restic, STATE=self.root, STAGE=self.root / 'capture', RUNTIME=self.root,
                           SOURCES={'nextcloud': (unit, src)}),
            patch.object(restic, 'preflight'),
            patch.object(restic, 'active', side_effect=['active', 'inactive']),
            patch.object(restic, 'run', side_effect=lambda *args: self.check(0)) as command,
            patch.object(restic, 'resume') as resume,
            patch.object(restic, 'dump_database', side_effect=RuntimeError('dump')),
            patch.object(fcntl, 'flock', wraps=fcntl.flock) as lock,
        ):
            with self.assertRaisesRegex(RuntimeError, 'dump'):
                restic.prepare()
            self.assertEqual(lock.call_args_list[0].args, (ANY, fcntl.LOCK_EX))
            command.assert_called_once_with('systemctl', 'stop', unit)
            resume.assert_called_once()
        self.check(0, ACTIVE, RUNNING, READY, b'')


if __name__ == '__main__':
    unittest.main()
