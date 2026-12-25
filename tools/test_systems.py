"""Exercise the recipes offline, replacing only the expensive CLI entry points."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, 'tools')
import evaluations
import linux_hosts
from m1_common import Failure, capture, run_process
from test_static import VALID, WORKFLOW
from test_synthetic import FILES, tool


# Each child proves dispatch on the same fresh store, without network or Nix builds.
STAGE = '''
if __name__ == '__main__':
    import os, sys
    from pathlib import Path
    root = Path(os.environ['TMPDIR'])
    assert root == Path.home() and root.stat().st_mode & 0o777 == 0o700
    assert 'CANARY' not in os.environ
    assert set(os.listdir('/proc/self/fd')) == set('0123')  # including listdir
    stage = Path(__file__).stem
    with open('log', 'a') as log:
        print(stage, root, file=log)
    store = root / 'store'
    if stage == 'test_synthetic':
        assert not store.exists()
        print('"synthetic-v1"')
    else:
        assert sys.argv[1:] == [str(store)]
        if stage == 'prepare':
            (store / 'nix/store').mkdir(parents=True)
            db = store / 'nix/var/nix/db/db.sqlite'
            db.parent.mkdir(parents=True)
            db.write_bytes(b'fresh')
            (store / '.fixture-store').touch()
        else:
            assert (store / 'nix/var/nix/db/db.sqlite').read_bytes() == b'fresh'
            if stage == 'linux_hosts':
                (store / 'nix/store' / ('0' * 32 + '-hosts.drv')).write_bytes(b'drv')
            sys.stdout.buffer.write(Path(stage).read_bytes())
    sys.exit(0)
'''


def namespace_probe():
    # Run inside the Linux child under the recipe's subreaper. Replace the
    # resolver command with pinned coreutils, retaining the namespace setup.
    home = os.environ['HOME']
    paths = capture(tool('nix-store'), '--extra-experimental-features', 'read-only-local-store',
                    '--store', 'local?read-only=true', '-qR', Path(tool('true')).parents[1],
                    env=dict(HOME=home, NIX_CONF_DIR=home))
    bindings = []
    for path in paths.splitlines():
        assert re.fullmatch(linux_hosts.devdsk.PREFIX + rb'[A-Za-z0-9+._=-]+', path)
        bindings.extend(['--ro-bind', path, path])

    def probe(*args, **kwargs):
        prefix = args[:args.index('--') + 1]
        missing = run_process(*prefix, tool('ls'), '/absent', **kwargs)
        assert missing.returncode == 2 and b'/absent' in missing.stderr
        result = run_process(*prefix, tool('true'), **kwargs)
        assert (result.returncode, result.stdout, result.stderr) == (0, b'', b'')
        raise StopIteration

    linux_hosts.run_process = probe
    try:
        linux_hosts.lookups(bindings, '/unused', b'')
    except StopIteration:
        return
    raise AssertionError('missing probe')


class Systems(unittest.TestCase):
    def setUp(self):
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = dict(PATH=os.environ['PATH'], HOME=str(self.repo), TMPDIR=str(self.repo), CANARY='test')
        shutil.copy('justfile', self.repo)
        (self.repo / 'tools').mkdir()
        for path in Path('tools').glob('*.py'):
            text = path.read_text()
            if path.stem in ('test_synthetic', 'prepare', 'evaluations', 'linux_hosts'):
                text = STAGE + text
            (self.repo / path).write_text(text)
        (self.repo / 'test.nix').write_text('{ }\n')
        (self.repo / 'test.sh').write_text('true\n')
        (self.repo / WORKFLOW).parent.mkdir(parents=True)
        (self.repo / WORKFLOW).write_text(VALID)
        for cmd in (['init', '-q', '--template='], ['add', '.']):
            subprocess.run(['git', *cmd], cwd=self.repo, env=self.env, check=True, timeout=5)

        prefix = '/nix/store/' + '0' * 32 + '-'
        data = b''
        for target, name in [('DevDsk', 'home-manager-generation'),
                             ('stonebark', 'nixos-system-test-node-26.11.20261220.054708a'),
                             ('iso', 'nixos-minimal-26.11.20261220.054708a-x86_64-linux.iso'),
                             ('breezora', 'darwin-system-26.11.4748a9b')]:
            system = 'aarch64-darwin' if target == 'breezora' else 'x86_64-linux'
            data += f'{{"drvPath":"{prefix}{name}.drv","system":"{system}","target":"{target}"}}\n'.encode()
        (self.repo / 'evaluations').write_bytes(data)
        hosts = (f'{{"drvPath":"{prefix}hosts.drv","getent":"{prefix}getent-glibc-2.42-1",'
                 f'"output":"{prefix}hosts","stdenvNoCC":"{prefix}stdenv-linux-no-cc",'
                 f'"system":"x86_64-linux","target":"stonebark-hosts"}}\nbuilt: {prefix}hosts\n'
                 'budget controls: absent (2), rejected 192.0.2.21\n' + ''.join(
                     f'{n}.example.invalid -> 192.0.2.10\n' for n in ('budget', 'files', 'agent'))).encode()
        (self.repo / 'linux_hosts').write_bytes(hosts)
        self.data, self.hosts = data, hosts

    def just(self, *args):
        return subprocess.run(['just', *args], cwd=self.repo, env=self.env, capture_output=True, timeout=30)

    def test_dispatch(self):
        static = self.just('static')
        self.assertEqual(static.returncode, 0, static.stderr)
        seen = set()
        for mode, stages, out in [('evaluation', ['evaluations'], self.data),
                                  ('linux-integration', ['linux_hosts'], self.hosts),
                                  ('check', ['evaluations', 'linux_hosts'], static.stdout + self.data + self.hosts)]:
            result = self.just(mode)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((result.stderr, result.stdout), (b'', out))
            log = self.repo / 'log'
            names, roots = zip(*(line.split() for line in log.read_text().splitlines()))
            self.assertEqual(list(names), ['test_synthetic', 'prepare', *stages])
            self.assertEqual(set(roots), {roots[0]})
            self.assertNotIn(roots[0], seen)
            seen.add(roots[0])
            self.assertFalse(Path(roots[0]).exists())
            log.unlink()

    def test_check_stops_before_preparation_on_invalid_workflow(self):
        (self.repo / WORKFLOW).write_text('on: [')
        result = self.just('check')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b'check.yml', result.stderr)
        self.assertFalse((self.repo / 'log').exists())

    def test_schema_status(self):
        path = self.repo / 'tools/test_synthetic.py'
        text = path.read_text()
        for status, err, reason in [(0, 'CANARY', 'unexpected stderr'), (7, 'CANARY', 'unknown'),
                                    (1, 'namespace denied\nCANARY', 'unknown'), (1, 'namespace denied', 'namespace denied')]:
            fault = f'print({err!r}, file=sys.stderr); sys.exit({status})'
            path.write_text(text.replace('sys.exit(0)' if not status else 'assert not store.exists()', fault, 1))
            result = self.just('evaluation')
            self.assertEqual((result.returncode, result.stdout), (1, b''))
            self.assertNotIn(b'CANARY', result.stderr)
            self.assertIn(f'M1 failed: test_synthetic failed: {reason}\n'.encode(), result.stderr)
            log = self.repo / 'log'
            self.assertEqual([line.split()[0] for line in log.read_text().splitlines()], ['test_synthetic'])
            log.unlink()

    def test_schema_stages(self):
        # Exercise the real schema CLI, replacing only the isolated subprocess.
        for file in FILES:
            (self.repo / file.parent).mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, self.repo / file)
        path = self.repo / 'tools/test_synthetic.py'
        text = path.read_text().removeprefix(STAGE)
        denied = b'unshare: unshare failed: Operation not permitted\n'
        mapping = b'unshare: write failed /proc/self/uid_map: Operation not permitted\n'
        execute = b'unshare: failed to execute ' + os.fsencode(tool('strace')) + b': '
        for status, err, trace, reason in [
            (1, denied, None, 'namespace denied'),
            (1, b'unshare: unshare failed: Invalid argument\n', None, 'namespace creation'),
            (1, mapping, None, 'uid mapping'),
            (1, b'unshare: cannot open /proc/self/gid_map: Permission denied\n', None, 'gid mapping'),
            (1, b'unshare: write failed /proc/self/setgroups: Operation not permitted\n', None, 'setgroups'),
            (126, execute + b'Permission denied\n', None, 'child exec'),
            (127, execute + b'No such file or directory\n', None, 'child exec'),
            (1, b'unshare: CANARY', None, 'unshare unknown'),
            (1, denied + mapping, None, 'unshare unknown'),
            (1, b'unshare: cannot open /proc/self/setgroups: No such file or directory\n', None, 'unshare unknown'),
            (1, mapping + b'CANARY\n', None, 'unshare unknown'),
            (1, mapping.replace(b'uid_map', b'CANARY/uid_map'), None, 'unshare unknown'),
            (1, mapping.replace(b'Operation not permitted', b'CANARY'), None, 'unshare unknown'),
            (1, denied.rstrip(), None, 'unshare unknown'),
            (7, mapping, None, 'unshare unknown'),
            (1, mapping, b'', 'unshare unknown'),
            (126, b'unshare: failed to execute /CANARY/strace: Permission denied\n', None, 'unshare unknown'),
            (127, execute + b'Permission denied\n', None, 'unshare unknown'),
            (1, os.fsencode(tool('strace')) + b': ptrace: CANARY', None, 'ptrace'),
            (1, b'strace: Cannot open /ptrace/CANARY', b'', 'strace'),
            (127, b'setpriv: landlock_create_ruleset failed: CANARY', b'', 'Landlock'),
            (1, b'setpriv: failed to execute /landlock/CANARY', b'', 'setpriv'),
            (0, b'', None, 'network trace'), (0, b'', b'CANARY', 'network trace'),
            (1, b'@nix CANARY', b'', 'schema evaluation'),
            (0, b'CANARY', b'', 'schema stderr'), (0, b'', b'', 'schema marker'),
            (1, b'CANARY', b'', 'schema rejection'),
        ]:
            with self.subTest(reason=reason):
                stub = f'''
    def run_process(*cmd, **kwargs):
        import subprocess
        data = {trace!r}
        if data is not None:
            cmd[cmd.index('-o') + 1].write_bytes(data)
        if {reason == 'schema rejection'} and cmd[-1] == PROBE:
            return subprocess.CompletedProcess(cmd, 0, MARKER, b'')
        out = b'CANARY' if {reason == 'schema marker'} else MARKER
        if {err.startswith(b'unshare:')}:
            out = b'' if data is None else b'CANARY'
        return subprocess.CompletedProcess(cmd, {status}, out, {err!r})
'''
                path.write_text(text.replace('    os.umask(0o077)', '    os.umask(0o077)' + stub))
                result = self.just('linux-integration')
                self.assertEqual((result.returncode, result.stdout), (1, b''))
                self.assertNotIn(b'CANARY', result.stderr)
                self.assertIn(f'M1 failed: test_synthetic failed: {reason}\n'.encode(), result.stderr)
                self.assertFalse((self.repo / 'log').exists())  # no preparation

    def test_namespace_exit(self):
        path = self.repo / 'tools/linux_hosts.py'
        probe = "sys.path.insert(0, 'tools'); import test_systems; test_systems.namespace_probe()"
        path.write_text(path.read_text().replace('sys.exit(0)', probe + '; sys.exit(0)', 1))
        result = self.just('linux-integration')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((result.stdout, result.stderr), (self.hosts, b''))

    def test_live_reader(self):
        root = self.repo / 'work'
        root.mkdir()
        with subprocess.Popen([sys.executable, '-I', '-B', '-'], cwd=root, stdin=subprocess.PIPE) as reader:
            with self.assertRaisesRegex(Failure, 'unexpected descendant'):
                evaluations.cleanup(root, root.lstat())
            reader.communicate(timeout=5)
        self.assertTrue(root.is_dir())

    def test_cleanup_denied(self):
        path = self.repo / 'tools/m1_systems.py'
        path.write_text(path.read_text() + '''
def deny(event, args):
    if event == 'shutil.rmtree':
        raise PermissionError('cleanup denied')
sys.addaudithook(deny)
''')
        result = self.just('linux-integration')
        self.assertEqual((result.returncode, result.stdout), (1, b''))
        self.assertIn(b'M1D1 - cleanup io -', result.stderr)
        self.assertNotIn(b'cleanup denied', result.stderr)
        root, = self.repo.glob('systems.*')
        self.assertIn(b'check retained scratch', result.stderr)
        self.assertNotIn(os.fsencode(root), result.stderr)
        self.assertTrue((root / 'store/.fixture-store').exists())

    def test_stop(self):
        (self.repo / 'test.nix').write_text('let')
        self.assertNotEqual(self.just('check').returncode, 0)
        self.assertFalse((self.repo / 'log').exists())
        for mode, stage, data in [('evaluation', 'evaluations', self.data), ('linux-integration', 'linux_hosts', self.hosts)]:
            for bad in (b'', data[:-1], data * 2, data.replace(b'linux', b'other')):
                (self.repo / stage).write_bytes(bad)
                result = self.just(mode)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b'check retained scratch', result.stderr)
                self.assertIn(b'M1D1 - report invalid -', result.stderr)
                self.assertFalse(result.stdout)
            self.assertNotEqual(self.just('--set', 'm1', 'true', mode).returncode, 0)

    def test_incomplete(self):
        for stage, fault in [('test_synthetic', 'print("extra")'), ('prepare', 'sys.exit(0)'),
                             ('evaluations', 'print("warning", file=sys.stderr)'), ('linux_hosts', 'sys.exit(7)')]:
            path = self.repo / 'tools' / (stage + '.py')
            text = path.read_text()
            anchor = 'store = root' if stage == 'prepare' else 'sys.exit(0)'
            path.write_text(text.replace(anchor, fault + '; ' + anchor, 1))
            result = self.just('check')
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b'check retained scratch', result.stderr)
            self.assertNotIn(b'drvPath', result.stdout)
            log = self.repo / 'log'
            self.assertEqual(log.read_text().splitlines()[-1].split()[0], stage)
            path.write_text(text)
            log.unlink()

    def test_child_diagnostics(self):
        for mode, stage, fault, reason in [
            ('evaluation', 'evaluations', 'print("CANARY", file=sys.stderr)', 'stderr'),
            ('evaluation', 'evaluations', 'sys.exit(73)', 'exit'),
            ('linux-integration', 'linux_hosts', 'os.kill(os.getpid(), 15)', 'signal'),
        ]:
            path = self.repo / 'tools' / (stage + '.py')
            text = path.read_text()
            path.write_text(text.replace('sys.exit(0)', fault + '; sys.exit(0)', 1))
            result = self.just(mode)
            self.assertEqual((result.returncode, result.stdout), (1, b''))
            self.assertIn(f'M1 failed: {mode} M1D1 - {stage} {reason} -\n'.encode(), result.stderr)
            self.assertNotIn(b'CANARY', result.stderr)
            self.assertNotIn(os.fsencode(self.repo), result.stderr)
            path.write_text(text)

    def test_shared_evaluator_diagnostics(self):
        # Real nested evaluation and direct Linux calls. Only preparation,
        # schema and the operations feeding the first isolated command are fake.
        for name in ('evaluations', 'linux_hosts'):
            path = self.repo / f'tools/{name}.py'
            path.write_text(path.read_text().removeprefix(STAGE))
        schema = self.repo / 'tools/test_synthetic.py'
        schema.write_text(schema.read_text().replace('assert not store.exists()', 'pass'))
        path = self.repo / 'tools/devdsk.py'
        text = path.read_text()
        stub = """
import subprocess
sources.project = lambda: b'{"nodes":{}}'
sources.GRAPH = hashlib.sha256(sources.project()).hexdigest()
inventory = snapshot = lambda *args: None
capture = lambda *args, **kwargs: b''
def run_process(*cmd, **kwargs):
    payload = TRACE
    if payload is not None:
        cmd[cmd.index('-o') + 1].write_bytes(payload)
    return subprocess.CompletedProcess(cmd, CODE, b'', b'::error::CANARY')
"""
        for trace, code, reason in [(None, -15, 'signal invalid'), (b'', 0, 'stderr valid'),
                                    (b'CANARY', 73, 'exit invalid')]:
            anchor = "if __name__ == '__main__':"
            path.write_text(text.replace(anchor, stub.replace('TRACE', repr(trace)).replace('CODE', str(code)) + anchor))
            for mode, target in [('evaluation', 'DevDsk'), ('linux-integration', 'stonebark-hosts')]:
                result = self.just(mode)
                self.assertEqual((result.returncode, result.stdout), (1, b''))
                self.assertNotIn(b'CANARY', result.stderr)
                self.assertIn(f'M1 failed: {mode} M1D1 {target} path-info {reason}\n'.encode(), result.stderr)

    def test_prepare_diagnostics(self):
        path = self.repo / 'tools/prepare.py'
        text = path.read_text().removeprefix(STAGE)
        for fault, expected in [
            ("raise Failure('archive HTTP 429')", b'archive HTTP 429'),
            ("raise TimeoutError('CANARY')", b'M1D1 - download timeout -'),
            ("capture(sys.executable, '-I', '-c', 'import sys; sys.exit(\"CANARY\")')",
             b'M1D1 - download exit -'),
        ]:
            # Replace the entire network boundary; the archive server is never contacted.
            start = text.index('def download(')
            end = text.index('def prepare(')
            stub = "sources.project = lambda: b'{\"nodes\":{\"a\":{}}}'\nsources.GRAPH = hashlib.sha256(sources.project()).hexdigest()\n"
            path.write_text(text[:start] + stub + 'def download(*args):\n    ' + fault + '\n' + text[end:])
            result = self.just('evaluation')
            self.assertEqual((result.returncode, result.stdout), (1, b''))
            self.assertIn(expected, result.stderr)
            self.assertNotIn(b'CANARY', result.stderr)

    def test_second_schema(self):
        path = self.repo / 'tools/evaluations.py'
        path.write_text(path.read_text().removeprefix(STAGE))
        path = self.repo / 'tools/test_synthetic.py'
        path.write_text(path.read_text().replace('assert not store.exists()',
                                                 "if store.exists(): sys.exit('uid mapping')"))
        result = self.just('evaluation')
        self.assertEqual((result.returncode, result.stdout), (1, b''))
        self.assertIn(b'M1D1 - test_synthetic uid-mapping -', result.stderr)


if __name__ == '__main__':
    unittest.main()
