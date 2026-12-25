"""Offline isolation preflight, not a hosted gate or a system check."""
import os
from pathlib import Path
import stat
import sys
import tempfile

sys.path.insert(0, 'tools')
import devdsk
import evaluations
import linux_hosts
from m1_common import emit, require, run_process
from prepare import validate_destination
from test_synthetic import MARKER, tool


def namespace_probe(home):
    # Substitute pinned coreutils for getent, retaining the lookup sandbox.
    require(not os.stat(tool('bwrap')).st_mode & (stat.S_ISUID | stat.S_ISGID), 'need rootless bwrap')
    root = Path(tool('cat')).parents[1]
    query = run_process(tool('nix-store'), '--extra-experimental-features', 'read-only-local-store',
                        '--store', 'local?read-only=true', '-qR', root,
                        env=dict(HOME=home, TMPDIR=home, NIX_CONF_DIR=home))
    require(not query.returncode and not query.stderr, 'closure query failed')
    paths = linux_hosts.closure_paths(query.stdout)
    require(os.fsencode(root) in paths, 'missing coreutils')
    bindings = []
    for path in paths:
        bindings.extend(['--ro-bind', path, path])
    data = b'127.0.0.1 localhost\n'
    with linux_hosts.sandbox(bindings, data, tool('ls'), '/absent') as missing:
        expected = b"ls: cannot access '/absent': No such file or directory\n"
        require((missing.returncode, missing.stdout, missing.stderr) == (2, b'', expected), 'missing negative control')
    with linux_hosts.sandbox(bindings, data, tool('cat'), '/etc/hosts') as result:
        require((result.returncode, result.stdout, result.stderr) == (0, data, b''), 'missing hosts data')


if __name__ == '__main__':
    os.umask(0o077)
    stage = 'preflight'
    try:
        require(len(sys.argv) == 1 and sys.flags.isolated and sys.executable.startswith('/nix/store/')
                and sys.platform == 'linux' and os.uname().machine == 'x86_64'
                and os.getuid() == os.geteuid() != 0, 'need pinned non-root x86_64 Linux')
        parent = validate_destination(os.environ.get('TMPDIR', '') + '/store').parent
        evaluations.subreaper()
        work = Path(tempfile.mkdtemp(prefix='runner.', dir=parent))
        before = work.lstat()
        stage = 'schema'
        require(evaluations.child('test_synthetic', root=work) == MARKER, 'incomplete schema test')
        evaluations.idle()
        stage = 'evaluator'
        os.environ['M1_CHILD'] = '1'  # Suppress raw closure-query diagnostics.
        home, store = work / 'home', work / 'store'
        home.mkdir()
        store.mkdir()
        result = devdsk.isolated(store, home, tool('nix-instantiate'), '--store', 'dummy://',
                                 '--eval', '--strict', '--json', '--restrict-eval', '--expr', 'true')
        require((result.returncode, result.stdout, result.stderr) == (0, b'true\n', b''), 'evaluator failed')
        evaluations.idle()
        stage = 'bubblewrap'
        namespace_probe(home)
        stage = 'cleanup'
        evaluations.cleanup(work, before)
        emit('offline isolation passed\n')
    except evaluations.PublicFailure as error:
        sys.exit(f'runner failed: {error}')
    except Exception:
        sys.exit(f'runner failed: {stage}')
