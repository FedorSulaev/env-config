"""Offline preparation controls; never contact an archive server here."""
from contextlib import contextmanager
import http.client
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, 'tools')
import prepare
from diagnostics import detail
import m1_common
from m1_common import Failure


def stalled_request(state, store):
    # Model the signal state inherited by the CLI, in a disposable process.
    if state == 'ignored':
        signal.signal(signal.SIGALRM, signal.SIG_IGN)
    if state == 'blocked':
        signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGALRM})
    alarm = signal.alarm
    with patch.object(signal, 'alarm', lambda seconds: alarm(1 if seconds == 120 else seconds)), \
            patch('http.client.HTTPSConnection') as connect, \
            patch.object(prepare, 'capture', side_effect=AssertionError('unexpected import')):
        response = connect.return_value.getresponse.return_value
        response.status, response.length = 200, 4

        def slow_body():
            time.sleep(2)
            yield b'data'
            yield b''

        response.read.side_effect = slow_body()
        prepare.prepare(store)


class Prepare(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = prepare.sources.project()
        cls.nodes = list(json.loads(cls.data)['nodes'].values())

    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=os.environ['TMPDIR'])
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.store = self.root / 'store'
        self.fault = None
        self.enterContext(patch.dict(os.environ, TMPDIR=scratch.name))
        self.enterContext(patch.object(prepare.sources, 'project', return_value=self.data))
        self.run_nix = self.enterContext(patch.object(prepare, 'capture', side_effect=self.nix))
        self.connect = self.enterContext(patch('http.client.HTTPSConnection'))
        self.client = self.connect.return_value
        self.client.getresponse.side_effect = self.response

    def response(self):
        sock = Mock()
        sock.makefile.return_value = io.BytesIO(b'HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\ndata')
        response = http.client.HTTPResponse(sock)
        response.begin()
        return response

    def nix(self, tool, *args, env):
        home = str(self.store / 'home')
        self.assertEqual(env, dict(HOME=home, TMPDIR=home, NIX_CONF_DIR=home))
        self.assertEqual(args[:13], ('--extra-experimental-features', 'nix-command', '--store', self.store,
                                     '--option', 'builders', '', '--option', 'substituters', '',
                                     '--option', 'download-attempts', '1'))
        self.assertIn('--offline', args)
        if 'prefetch-file' in args:
            node = self.nodes[self.run_nix.call_count - 1]
            self.connect.assert_called_with('codeload.github.com', timeout=30)
            self.client.request.assert_called_with('GET', f"/{node['repo']}/tar.gz/{node['rev']}")
            archive, = Path(home).glob('*.tar.gz')
            self.assertEqual(archive.read_bytes(), b'data')
            self.assertEqual(args[-4:], ('--unpack', '--expected-hash', node['narHash'], archive.as_uri()))
            path = self.store / node['path'][1:]
            path.mkdir(parents=True)
            if self.run_nix.call_count == 1:
                db = self.store / 'nix/var/nix/db/db.sqlite'
                db.parent.mkdir(parents=True)
                db.write_bytes(b'' if self.fault == 'database' else b'fixture')
                if self.fault == 'missing':
                    path.rmdir()
            reply = dict(hash=node['narHash'], storePath=node['path'])
            if self.run_nix.call_count == 2:
                if self.fault == 'fetch':
                    raise Failure('fetch failed')
                if self.fault in ('hash', 'storePath'):
                    reply[self.fault] = 'wrong'
            return (json.dumps(reply, separators=(',', ':')) + '\n').encode()
        if 'path-info' in args:
            if self.fault == 'inventory':
                return b''
            return b''.join(node['path'].encode() + b'\n' for node in self.nodes)
        if 'verify' in args:
            if self.fault == 'verify':
                raise Failure('verify failed')
            if self.fault == 'publish':
                (self.store / '.fixture-store').write_bytes(b'keep')
            return b''
        self.fail('unexpected command')

    def test_archive_deadline(self):
        for state in ('default', 'ignored', 'blocked'):
            with self.subTest(state=state):
                store = self.root / state
                child = subprocess.run([sys.executable, '-I', '-B', __file__, '--stall', state, store],
                                       capture_output=True, timeout=10)
                self.assertEqual(child.returncode, -signal.SIGALRM, child.stderr)
                self.assertEqual(os.listdir(store), ['home'])

    def test_compressed_limit(self):
        limit = 256 * 1024**2
        exact, over = self.response(), self.response()
        exact.length, over.length = limit, limit + 1
        self.client.getresponse.side_effect = [exact, over]
        with tempfile.TemporaryFile(dir=self.root) as archive:
            archive.seek(limit - 4)  # simulate all but the last four bytes with a sparse file
            prepare.download(self.nodes[0], archive)
            self.assertEqual(archive.tell(), limit)
            archive.seek(limit - 3)
            with self.assertRaisesRegex(Failure, 'archive too large'):
                prepare.download(self.nodes[0], archive)
            self.assertEqual(archive.tell(), limit - 3)

    def test_redirect(self):
        response = Mock(status=302, headers={'Location': 'https://other.invalid/archive'})
        self.client.getresponse.side_effect = [response]
        with self.assertRaisesRegex(Failure, 'HTTP 302'):
            prepare.prepare(str(self.store))
        self.connect.assert_called_once_with('codeload.github.com', timeout=30)
        first = self.nodes[0]
        self.client.request.assert_called_once_with('GET', f"/{first['repo']}/tar.gz/{first['rev']}")
        response.read.assert_not_called()
        self.run_nix.assert_not_called()
        self.assertNotIn('.fixture-store', os.listdir(self.store))

    def test_short_download(self):
        partial = self.response()
        partial.length += 1
        self.client.getresponse.side_effect = [self.response(), partial]
        with self.assertRaisesRegex(Failure, 'incomplete'):
            prepare.prepare(str(self.store))
        self.assertEqual(self.client.request.call_count, 2)
        self.assertEqual(self.run_nix.call_count, 1)
        self.assertNotIn('.fixture-store', os.listdir(self.store))

    def test_completion(self):
        prepare.prepare(str(self.store))
        self.assertEqual(self.client.request.call_count, 16)
        self.assertEqual(self.run_nix.call_count, 18)
        marker = self.store / '.fixture-store'
        self.assertEqual(marker.read_bytes(), b'')
        self.assertEqual(marker.lstat().st_nlink, 1)
        with self.assertRaises(FileExistsError):
            prepare.prepare(str(self.store))
        self.assertEqual(self.run_nix.call_count, 18)

    def test_incomplete_store(self):
        for self.fault in ('missing', 'database', 'inventory', 'verify'):
            self.store = self.root / self.fault
            self.run_nix.reset_mock()
            with self.subTest(fault=self.fault), self.assertRaises((Failure, FileNotFoundError)):
                prepare.prepare(str(self.store))
            self.assertFalse((self.store / '.fixture-store').exists())

    def test_marker_collision(self):
        self.fault = 'publish'
        with self.assertRaises(FileExistsError):
            prepare.prepare(str(self.store))
        self.assertEqual((self.store / '.fixture-store').read_bytes(), b'keep')

    def test_publication_interrupted(self):
        marker = self.store / '.fixture-store'
        with patch.object(os, 'link', side_effect=OSError), self.assertRaises(OSError):
            prepare.prepare(str(self.store))
        self.assertNotIn(marker.name, os.listdir(self.store))

        self.store = self.root / 'second'
        self.run_nix.reset_mock()
        with patch.object(Path, 'unlink', side_effect=OSError), self.assertRaises(OSError):
            prepare.prepare(str(self.store))
        self.assertEqual((self.store / marker.name).lstat().st_nlink, 2)

    def test_partial_fetch(self):
        for self.fault in ('hash', 'storePath', 'fetch'):
            self.store = self.root / self.fault
            self.run_nix.reset_mock()
            with self.subTest(fault=self.fault), self.assertRaisesRegex(Failure, 'prefetch|fetch failed'):
                prepare.prepare(str(self.store))
            self.assertEqual(self.run_nix.call_count, 2)
            self.assertFalse((self.store / '.fixture-store').exists())

    def test_indirect_or_public_parent(self):
        link = self.root / 'alias'
        link.symlink_to(self.root)
        public = self.root / 'public'
        public.mkdir()
        public.chmod(0o755)
        for path in (link, public):
            with patch.dict(os.environ, TMPDIR=str(path)), self.assertRaises(Failure):
                prepare.destination(str(path / 'store'))

    def test_graph_before_fetch(self):
        with patch.object(prepare.sources, 'project', return_value=b'{"nodes":{}}'), \
                patch.object(prepare, 'capture') as fetch:
            with self.assertRaisesRegex(Failure, 'graph'):
                prepare.prepare(str(self.store))
            fetch.assert_not_called()
            self.connect.assert_not_called()
            self.assertFalse((self.store / '.fixture-store').exists())

    def test_no_store_at_swept_scratch_root(self):
        cache = self.root / 'cache'
        cache.mkdir(mode=0o700)
        with patch.dict(os.environ, TMPDIR=str(cache)), self.assertRaises(Failure):
            prepare.destination(str(cache / 'scratch'))
        self.assertEqual(os.listdir(cache), [])

    def test_no_store_in_swept_scratch(self):
        swept = self.root / 'cache/scratch/job'
        swept.mkdir(parents=True, mode=0o700)
        with patch.dict(os.environ, TMPDIR=str(swept)), self.assertRaises(Failure):
            prepare.destination(str(swept / 'store'))
        self.assertEqual(os.listdir(swept), [])

    def test_destination(self):
        existing = self.root / 'existing'
        existing.mkdir()
        (existing / 'keep').write_bytes(b'keep')
        link = self.root / 'link'
        link.symlink_to(self.store)
        for name in ('/', 'store', str(existing), str(link), str(existing / 'other'),
                     *[f'{self.root}/{tail}' for tail in ('../store', './store', '/store', 'store/',
                                                          'a?root=x', 'a#b', 'a:b', 'a b', 'a\n')]):
            with self.subTest(name=name), self.assertRaises((Failure, FileExistsError)):
                prepare.destination(name)
        self.assertEqual((existing / 'keep').read_bytes(), b'keep')
        self.assertTrue(link.is_symlink())
        self.assertEqual(prepare.destination(str(self.store)), self.store)
        self.assertEqual(self.store.stat().st_mode & 0o777, 0o700)

    def test_primary_before_archive_close(self):
        class Archive:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                raise OSError('secondary')

        with patch.object(tempfile, 'NamedTemporaryFile', return_value=Archive()), \
                patch.object(prepare, 'download', side_effect=Failure('primary', reason='exit')), \
                self.assertRaisesRegex(Failure, 'primary') as raised:
            prepare.prepare(str(self.store))
        self.assertEqual((raised.exception.operation, raised.exception.reason), ('download', 'exit'))
        self.run_nix.assert_not_called()

    def test_prefetch_process_close(self):
        node = self.nodes[0]
        expected = dict(hash=node['narHash'], storePath=node['path'])
        valid = (json.dumps(expected, separators=(',', ':')) + '\n').encode()
        with patch.object(prepare, 'capture', m1_common.capture), patch.object(subprocess, 'Popen') as launch:
            proc = launch.return_value
            proc.returncode = 0
            proc.__exit__.side_effect = OSError
            for out, reason in [(b'bad', 'invalid'), (valid, 'io')]:
                self.store = self.root / reason
                launch.reset_mock()
                proc.communicate.return_value = out, b''
                with self.subTest(reason=reason), self.assertRaises((Failure, OSError)) as raised:
                    prepare.prepare(str(self.store))
                error = detail(raised.exception)
                self.assertEqual((error.operation, error.reason), ('import', reason))
                launch.assert_called_once()
                self.assertFalse((self.store / '.fixture-store').exists())

    def test_prefetch_archive_close(self):
        create = tempfile.NamedTemporaryFile

        @contextmanager
        def archive(**kwargs):
            try:
                with create(**kwargs) as file:
                    yield file
            finally:
                if self.run_nix.call_count == 2:
                    raise OSError('close')

        for self.fault, expected in [('hash', ('import', 'invalid')), ('valid', ('download', 'io'))]:
            self.store = self.root / self.fault
            self.run_nix.reset_mock()
            with self.subTest(fault=self.fault), patch.object(tempfile, 'NamedTemporaryFile', archive):
                with self.assertRaises((Failure, OSError)) as raised:
                    prepare.prepare(str(self.store))
                error = detail(raised.exception)
                self.assertEqual((error.operation, error.reason), expected)
                self.assertEqual(self.run_nix.call_count, 2)
                self.assertFalse((self.store / '.fixture-store').exists())


if __name__ == '__main__':
    if sys.argv[1:2] == ['--stall']:
        stalled_request(*sys.argv[2:])
    else:
        unittest.main()
