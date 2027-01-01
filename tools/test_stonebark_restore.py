"""Synthetic recovery tests. No live mounts, service manager, containers or secrets."""
import contextlib
import errno
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, call, patch

sys.path.insert(0, 'hosts/stonebark')
import restore as r

ID = 'ad' * 32


class Selection(unittest.TestCase):
    def test_explicit_mode_and_full_id_required(self):
        for args in ([ID], ['latest', '--apply'], [ID[:12], '--dry-run'],
                     [ID, '--ap'], [ID, '--target', 'set', '--apply']):
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                r.parse(['nextcloud', '--snapshot', *args])
        self.assertTrue(r.parse(['nextcloud', '--snapshot', ID, '--dry-run']).dry_run)

    def test_receipt_and_scope(self):
        record = dict(id=ID, paths=[str(r.CAPTURE)], tags=['f' * 32])
        r.select(record, ID, f'{ID} 123\n'.encode())
        for invalid in [dict(id='fe' * 32), dict(tags=['wrong']), dict(paths=['/']), dict(tags=[])]:
            with self.assertRaises(RuntimeError):
                r.select(record | invalid, ID, f'{ID} 123\n'.encode())
        for bad in [b'', f'{ID} 12\r\n'.encode(), ('fe' * 32 + ' 12\n').encode()]:
            with self.assertRaises(r.ReceiptError):
                r.select(record, ID, bad)


class Extraction(unittest.TestCase):
    def test_export_requires_writeback_on_parent_opened_before_extraction(self):
        state = Path('/synthetic/state')
        target = state / 'export-test'
        args = r.parse(['nextcloud', '--snapshot', ID, '--target', str(target)])
        args.receipt = Mock()
        args.receipt.resolve.return_value = args.receipt
        args.receipt.stat.return_value = Mock(st_uid=0, st_mode=0o600, st_size=68)
        args.receipt.read_bytes.return_value = f'{ID} 12\n'.encode()
        flags = r.os.O_DIRECTORY | r.os.O_NOFOLLOW
        for result in (-1, 0):
            ops = Mock()
            ops.open.side_effect = [41, 42]
            ops.extract.return_value = (target / 'nextcloud', target / 'nextcloud.dump')
            ops.syncfs.return_value = result
            output = io.StringIO()
            with (
                self.subTest(syncfs=result), contextlib.redirect_stdout(output),
                patch.object(r, 'STATE', state), patch.object(r, 'plan', return_value=1),
                patch.object(r, 'check_target'), patch.object(r, 'space'), patch.object(r, 'run'),
                patch.object(Path, 'mkdir', ops.mkdir), patch.object(r, 'extract', ops.extract),
                patch.object(r.os, 'open', ops.open), patch.object(r.os, 'close', ops.close),
                patch.object(r.os, 'fsync', ops.fsync), patch.object(r.os, 'sync', ops.sync),
                patch('ctypes.CDLL', return_value=ops), patch('ctypes.get_errno', return_value=errno.EIO),
            ):
                if result:
                    with self.assertRaises(OSError) as error:
                        r.recover([], args, 40)
                    self.assertEqual(error.exception.errno, errno.EIO)
                    self.assertNotIn('Verified extraction only:', output.getvalue())
                else:
                    r.recover([], args, 40)
                    self.assertIn('Verified extraction only:', output.getvalue())
                self.assertEqual(ops.mock_calls, [
                    call.open(state, flags), call.mkdir(mode=0o700), call.extract([], ID, target),
                    call.open(target, flags), call.fsync(42), call.close(42),
                    call.fsync(41), call.syncfs(41), call.close(41),
                ])

    def test_existing_or_unsafe_target_refused(self):
        with tempfile.TemporaryDirectory() as work:
            base = Path(work)
            item = base / 'set'
            with patch.object(r, 'REPO', base / 'repo'), patch.object(r, 'ROOT', base / 'live'):
                for name in ['live', 'repo', 'set']:
                    (base / name).mkdir(mode=0o700)
                (base / 'link').symlink_to(base)
                for target in [item, base / 'live/set', base / 'repo/set', base / 'link/set', Path('x')]:
                    with self.subTest(target=target), self.assertRaises(RuntimeError):
                        r.check_target(target)
                r.check_target(base / 'new')
                self.assertFalse((base / 'new').exists())

    def test_no_write_or_service_action_in_dry_run(self):
        with patch.object(r, 'run', return_value=b'') as call:
            r.extract(['restic'], ID, Path('/unused'), dry=True)
            self.assertEqual(call.call_count, 1)
            self.assertIn('--dry-run', call.call_args.args)
            self.assertIn(ID, call.call_args.args)
            self.assertNotIn('--delete', call.call_args.args)


class Cutover(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.root_fd = r.os.open(self.root, r.os.O_DIRECTORY)
        self.addCleanup(r.os.close, self.root_fd)
        self.pending = self.root / '.restore-pending'
        self.work = self.root / 'recovery'
        self.work.mkdir()
        self.html = self.work / 'nextcloud'
        self.html.mkdir()
        self.dump = self.work / 'nextcloud.dump'
        self.dump.write_bytes(b'PGDMP')
        for name in ('html', 'postgres'):
            (self.root / name).mkdir()
            (self.root / name / 'old').touch()
        for name, value in [('ROOT', self.root), ('PENDING', self.pending),
                            ('PROBE', self.root / 'probe')]:
            self.enterContext(patch.object(r, name, value))
        self.enterContext(patch.object(r.os, 'sync', side_effect=AssertionError('unchecked sync')))
        self.fsync = self.enterContext(patch.object(r.os, 'fsync'))
        libc = self.enterContext(patch('ctypes.CDLL')).return_value
        self.syncfs = libc.syncfs
        self.syncfs.return_value = 0
        self.enterContext(patch('ctypes.get_errno', return_value=errno.EIO))
        self.service = self.enterContext(patch.object(r, 'service'))
        self.enterContext(patch.object(r, 'offline'))
        self.import_db = self.enterContext(patch.object(r, 'import_database'))
        self.check_web = self.enterContext(patch.object(r, 'check_web'))
        self.enterContext(patch.object(r, 'stopped'))

    def apply(self):
        r.cutover(self.work, self.html, self.dump, ['nextcloud-cron.timer'], self.root_fd)

    def test_record_writeback_failure_prevents_moves(self):
        def fail_timer_record(fd):
            timers = self.pending / 'timers'
            if timers.exists() and r.os.path.samestat(r.os.fstat(fd), timers.stat()):
                self.assertEqual(timers.read_text(), 'nextcloud-cron.timer\n')
                raise OSError('record writeback')

        self.fsync.side_effect = fail_timer_record
        with self.assertRaisesRegex(OSError, 'record writeback'):
            self.apply()
        self.service.assert_not_called()
        for name in ('html', 'postgres'):
            self.assertTrue((self.root / name / 'old').exists())

    def test_failed_filesystem_sync_prevents_moves(self):
        self.syncfs.return_value = -1
        with self.assertRaises(OSError) as error:
            self.apply()
        self.assertEqual(error.exception.errno, errno.EIO)
        self.assertTrue(self.pending.is_dir())
        for name in ('html', 'postgres'):
            self.assertTrue((self.root / name / 'old').exists())

    def test_interrupted_second_move_keeps_interlock_and_originals(self):
        rename = Path.rename

        def interrupt(path, target):
            if target == self.pending / 'postgres':
                raise KeyboardInterrupt
            return rename(path, target)

        with patch.object(Path, 'rename', interrupt), self.assertRaises(KeyboardInterrupt):
            self.apply()
        self.assertTrue((self.pending / 'html/old').exists())
        self.assertTrue((self.root / 'postgres/old').exists())
        self.assertEqual((self.pending / 'source').read_text(), self.work.name + '\n')
        self.assertFalse(r.PROBE.exists())
        self.service.assert_called_with('stop', r.DB)

    def test_failed_directory_sync_stops_after_first_move(self):
        def fail_pending_parent(fd):
            if (self.pending / 'html').exists() and r.os.path.samestat(r.os.fstat(fd), self.pending.stat()):
                raise OSError('pending directory')

        self.fsync.side_effect = fail_pending_parent
        with self.assertRaisesRegex(OSError, 'pending directory'):
            self.apply()
        self.assertTrue((self.pending / 'html/old').exists())
        self.assertTrue((self.root / 'postgres/old').exists())
        self.import_db.assert_not_called()

    def test_failed_writeback_after_probe_blocks_publication(self):
        def fail_writeback():
            self.syncfs.return_value = -1

        self.check_web.side_effect = fail_writeback
        with self.assertRaises(OSError):
            self.apply()
        self.assertFalse(r.PROBE.exists())
        self.assertFalse((self.work / 'previous').exists())
        for name in ('html', 'postgres'):
            self.assertTrue((self.pending / name / 'old').exists())
        self.service.assert_called_with('stop', r.WEB)

    def test_failed_publication_sync_does_not_resume_timers(self):
        previous = self.work / 'previous'
        self.syncfs.side_effect = lambda fd: -1 if previous.exists() else 0
        with self.assertRaises(OSError):
            self.apply()
        self.assertTrue(previous.is_dir())
        self.service.assert_called_with('start', r.WEB)

    def test_import_failure_keeps_pair_and_blocks_web(self):
        self.import_db.side_effect = RuntimeError('failed')
        with self.assertRaises(RuntimeError):
            self.apply()
        self.assertTrue(self.pending.is_dir())
        self.assertFalse((self.root / 'probe').exists())
        for name in ('html', 'postgres'):
            self.assertTrue((self.pending / name / 'old').exists())
        self.assertFalse((self.root / 'html').exists())
        self.assertFalse(any(c.args == ('start', r.WEB) for c in self.service.call_args_list))

    def test_success_preserves_old_pair(self):
        self.check_web.side_effect = lambda: self.assertTrue((self.root / 'probe').is_file())
        self.apply()
        self.assertFalse((self.root / 'probe').exists())
        self.assertFalse(self.pending.exists())
        for name in ('html', 'postgres'):
            self.assertTrue((self.work / 'previous' / name / 'old').exists())
        self.assertTrue((self.root / 'html').is_dir())
        self.check_web.assert_called_once()
        self.assertEqual({call.args for call in self.syncfs.call_args_list}, {(self.root_fd,)})
        self.service.assert_called_with('start', 'nextcloud-cron.timer')

    def test_health_failure_stops_web_and_preserves_rollback(self):
        self.check_web.side_effect = RuntimeError('failed')
        with self.assertRaises(RuntimeError):
            self.apply()
        self.assertTrue(self.pending.is_dir())
        self.assertFalse((self.root / 'probe').exists())
        self.service.assert_called_with('stop', r.WEB)
        self.assertTrue((self.pending / 'postgres/old').exists())

    def test_never_resume_over_pending_recovery(self):
        self.pending.mkdir()
        with self.assertRaises(FileExistsError):
            self.apply()
        self.service.assert_not_called()


class Safety(unittest.TestCase):
    def test_refuse_noninteractive_and_mismatched_confirmation(self):
        with patch.object(r.sys.stdin, 'isatty', return_value=False), self.assertRaises(RuntimeError):
            r.confirm(ID)
        with patch.object(r.sys.stdin, 'isatty', return_value=True), patch('builtins.input', return_value='yes'), self.assertRaises(RuntimeError):
            r.confirm(ID)

    def test_apply_requires_private_console_before_extraction(self):
        args = r.parse(['nextcloud', '--snapshot', ID, '--apply'])
        with patch.object(r, 'confirm', side_effect=RuntimeError('declined')), patch.object(r, 'extract') as extract, patch.object(r, 'cutover') as swap:
            with self.assertRaisesRegex(RuntimeError, 'declined'):
                r.apply([], args, 1, None)
            extract.assert_not_called()
            swap.assert_not_called()

    def test_inadequate_reserve(self):
        with patch.object(r.shutil, 'disk_usage') as usage:
            usage.return_value.total = 100
            usage.return_value.free = 20
            with self.assertRaises(RuntimeError):
                r.space(Path('/unused'), 15)

    def test_refuse_unsuitable_layout(self):
        with tempfile.TemporaryDirectory() as work:
            html = Path(work)
            (html / 'version.php').write_text("$OC_VersionString = '36.0.0';")
            with self.assertRaises(RuntimeError):
                r.compatible(html)
            (html / 'version.php').write_text("$OC_VersionString = '35.0.4';")
            (html / 'config').mkdir()
            (html / 'config/stonebark.config.php').symlink_to('config.php')
            with self.assertRaises(RuntimeError):
                r.compatible(html)


if __name__ == '__main__':
    unittest.main()
