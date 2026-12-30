"""Offline unit tests: synthetic graph and fake HTTP only; real diverted Nix stores."""
import fcntl
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, 'tools')
import devdsk
import evaluations
import m1_common
import prepare
from m1_common import Failure, capture
from test_synthetic import tool


class Cache(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(dir=os.environ['TMPDIR']))
        self.before = self.root.lstat()
        self.cache = self.root / 'cache'
        self.tmp = self.root / 'scratch'
        for path in (self.cache, self.tmp):
            path.mkdir(mode=0o700)
        self.enterContext(patch.dict(os.environ, TMPDIR=str(self.tmp)))
        self.http = self.enterContext(patch('http.client.HTTPSConnection')).return_value
        self.nodes = {}
        self.bodies = {}
        self.pin('a', 'one')
        self.pin('b', 'two')

    def tearDown(self):
        evaluations.cleanup(self.root, self.before)

    def pin(self, name, text):
        src = self.root / text
        src.mkdir()
        content = text.encode()
        (src / 'public').write_bytes(content)
        nar = capture(tool('nix'), '--extra-experimental-features', 'nix-command', '--store',
                      'dummy://', '--offline', 'hash', 'path', src,
                      env=dict(HOME=str(self.tmp), NIX_CONF_DIR=str(self.tmp), TMPDIR=str(self.tmp))).decode().strip()
        path = prepare.sources.fixed_path(tool('nix-store'), self.tmp, nar)
        rev = hashlib.sha256(text.encode()).hexdigest()[:40]
        self.nodes[name] = dict(repo='example/' + name, rev=rev, narHash=nar, path=path)
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode='w') as tar:
            member = tarfile.TarInfo('source/public')
            member.size = len(content)
            tar.addfile(member, io.BytesIO(content))
        self.bodies[name] = gzip.compress(buf.getvalue(), mtime=0)

    def run_store(self, name, *misses):
        data = json.dumps(dict(nodes=self.nodes)).encode()
        responses = []
        for key in misses:
            if key == 429:
                responses.append(Mock(status=429))
                continue
            body = self.bodies[key]
            response = Mock(status=200, length=len(body))
            response.read.side_effect = [body, b'']
            responses.append(response)
        self.http.reset_mock()
        self.http.getresponse.side_effect = responses
        store = self.tmp / name
        with patch.object(prepare.sources, 'project', return_value=data), \
                patch.object(prepare.sources, 'GRAPH', hashlib.sha256(data).hexdigest()):
            prepare.prepare(str(store), str(self.cache))
        self.assertEqual(self.http.request.call_count, len(misses))
        devdsk.inventory(devdsk.prepared(str(store)), {n['path'] for n in self.nodes.values()})
        return store

    def test_selective_reuse(self):
        cold = self.run_store('cold', 'a', 'b')
        warm = self.run_store('warm')
        for node in self.nodes.values():
            file = Path(node['path'][1:]) / 'public'
            self.assertFalse((cold / file).samefile(warm / file))
            self.assertEqual((cold / file).read_bytes(), (warm / file).read_bytes())
        self.pin('b', 'three')
        self.run_store('changed', 'b')
        self.http.request.assert_called_once_with('GET', '/example/b/tar.gz/' + self.nodes['b']['rev'])
        self.assertEqual(len(list(self.cache.iterdir())), 3)

    def rejected(self, name, *misses, reason=Failure):
        with self.assertRaises(reason) as raised:
            self.run_store(name, *misses)
        self.assertEqual(self.http.request.call_count, len(misses))
        self.assertFalse((self.tmp / name / '.fixture-store').exists())
        return str(raised.exception)

    def test_paths(self):
        alias = self.root / 'alias'
        alias.symlink_to(self.root)
        public = self.root / 'public'
        public.mkdir()
        public.chmod(0o755)
        nested = self.tmp / 'nested'
        nested.mkdir(mode=0o700)
        paths = [public, alias / 'cache', self.tmp, nested, self.root, Path.cwd(),
                 self.root / '..' / self.root.name / 'cache', 'cache', self.root / 'absent']
        for i, self.cache in enumerate(paths):
            with self.subTest(path=self.cache):
                self.rejected(str(i), reason=(Failure, OSError))
                if self.cache in (self.tmp, self.root):
                    self.assertFalse((self.tmp / str(i)).exists())

    def test_swept_cache(self):
        self.cache = self.root / 'cache/scratch/archives'
        self.cache.mkdir(mode=0o700, parents=True)
        with self.assertRaisesRegex(Failure, 'unswept'):
            prepare.destination(str(self.tmp / 'swept'), str(self.cache))
        self.assertFalse((self.tmp / 'swept').exists())

    def test_exclusion(self):
        fd = os.open(self.cache, os.O_DIRECTORY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.rejected('race', reason=BlockingIOError)

    def test_unsafe_entries(self):
        self.run_store('cold', 'a', 'b')
        entry = next(self.cache.iterdir())
        original = self.root / 'original'
        entry.rename(original)
        for i, create in enumerate((lambda: entry.symlink_to(original), lambda: entry.hardlink_to(original),
                                    lambda: entry.touch(), lambda: os.mkfifo(entry))):
            create()
            with self.subTest(i=i):
                self.rejected(str(i))
            entry.unlink()
        (self.cache / '.pending').touch()
        self.rejected('partial')

    def test_corruption(self):
        self.run_store('cold', 'a', 'b')
        entry = next(self.cache.iterdir())
        entry.write_bytes(entry.read_bytes() + b'junk')
        self.assertIn('digest', self.rejected('corrupt'))

    def test_limit(self):
        with patch.object(prepare.archive_cache, 'MAX_BYTES', sum(map(len, self.bodies.values())) - 1):
            self.assertIn('capacity', self.rejected('full', 'a', 'b'))
        self.assertEqual(len(list(self.cache.iterdir())), 1)
        with patch.object(prepare.archive_cache, 'MAX_FILES', 1):
            self.assertIn('capacity', self.rejected('count'))

    def test_publication_interrupted(self):
        with patch.object(os, 'link', side_effect=OSError('interrupted')):
            self.rejected('interrupted', 'a', reason=OSError)
        self.assertEqual(os.listdir(self.cache), ['.pending'])
        self.rejected('refused')

    def test_bad_content(self):
        # A self-consistent compressed checksum must not authorize the wrong tree.
        with patch.object(m1_common, 'emit') as diagnostic:
            self.rejected('invalid', 'b')
            self.assertIn(b'hash mismatch', diagnostic.call_args_list[0].args[0])
        self.assertEqual(os.listdir(self.cache), [])
        self.run_store('valid', 'a', 'b')
        entry = next(p for p in self.cache.iterdir() if p.read_bytes() == self.bodies['a'])
        entry.write_bytes(self.bodies['b'])
        entry.rename(entry.with_suffix('.' + hashlib.sha256(self.bodies['b']).hexdigest()))
        with patch.object(m1_common, 'emit') as diagnostic:
            self.rejected('forged')
            self.assertIn(b'hash mismatch', diagnostic.call_args_list[0].args[0])

    def test_wrong_path(self):
        self.nodes['a']['path'] = self.nodes['b']['path']
        self.assertIn('prefetch result', self.rejected('wrong', 'a'))
        self.assertEqual(os.listdir(self.cache), [])

    def test_warm_inventory(self):
        self.run_store('cold', 'a', 'b')

        def extra(*cmd, **kwargs):
            data = capture(*cmd, **kwargs)
            if 'path-info' in cmd:
                (self.tmp / 'extra/nix/store/unregistered').mkdir()
            return data

        with patch.object(prepare, 'capture', extra):
            self.assertIn('inventory', self.rejected('extra'))

    def test_partial_progress(self):
        self.assertEqual(self.rejected('limited', 'a', 429), 'archive HTTP 429')
        self.assertEqual(len(list(self.cache.iterdir())), 1)
        self.run_store('later', 'b')

    def test_cli(self):
        # Use the real projection, but stop at the very first fake HTTP response.
        self.http.getresponse.return_value.status = 429
        for name, args in [('strict', []), ('local', ['--archive-cache', str(self.cache)]),
                           ('invalid', ['--archive-cache', str(self.tmp)])]:
            store = self.tmp / name
            argv = ['tools/prepare.py', str(store), *args]
            with patch.object(sys, 'argv', argv), patch.object(tempfile, 'tempdir', None), \
                    patch.dict(os.environ, ARCHIVE_CACHE='/invalid'), self.assertRaises(SystemExit) as exit:
                runpy.run_path(argv[0], run_name='__main__')
            if name == 'invalid':
                self.assertIn('separate absolute cache', exit.exception.code)
                self.http.request.assert_not_called()
            else:
                self.assertEqual(exit.exception.code, 'archive HTTP 429')
                self.http.request.assert_called_once()
            self.http.reset_mock()
            self.assertEqual(os.listdir(self.cache), [])
            self.assertFalse((store / '.fixture-store').exists())


if __name__ == '__main__':
    evaluations.subreaper()
    unittest.main()
