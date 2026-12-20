"""Run the four offline system evaluations without consuming the preparation."""
import ctypes
import os
from pathlib import Path
import shutil
import signal
import stat
import sys
import tempfile

sys.path.insert(0, 'tools')
import devdsk
from m1_common import Failure, emit, require, run_process
from test_synthetic import MARKER, tool


def child(script, *args, root):
    result = run_process(sys.executable, '-I', '-B', f'tools/{script}.py', *args,
                         env=dict(PATH=os.environ['PATH'], HOME=str(root), TMPDIR=str(root)), timeout=600)
    require(result.returncode == 0 and not result.stderr, f'{script} failed')
    return result.stdout


def idle():
    # As a Linux child subreaper even detached orphans come back to this CLI.
    try:
        os.waitpid(-1, os.WNOHANG)
    except ChildProcessError:
        return
    raise Failure('unexpected descendant')


def writable_dirs(path):
    # Nix creates read-only trees. Never chmod a file or follow a link.
    os.chmod(path, 0o700, follow_symlinks=False)
    with os.scandir(path) as entries:
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                writable_dirs(entry.path)


def evaluate(store, target):
    root = Path(tempfile.mkdtemp(prefix='evaluation.', dir=store.parent))
    try:
        before = root.lstat()
        view = root / 'store'
        copy = run_process(tool('cp'), '-RPT', '--reflink=auto', store, view, env={}, timeout=300)
        require((copy.returncode, copy.stdout, copy.stderr) == (0, b'', b''), 'copy failed')
        idle()
        data = devdsk.record(view, child('devdsk', view, target, root=root), target)
        idle()
        require(os.path.samestat(before, root.lstat()) and shutil.rmtree.avoids_symlink_attacks,
                'unsafe cleanup')
        writable_dirs(root)
        shutil.rmtree(root)
        require(root.name not in os.listdir(store.parent), 'incomplete cleanup')
        return data
    except BaseException:
        emit(f'{target}: check retained scratch {root}\n', 2)
        raise


def state(path, objects):
    # Only the NAR-verified public trees can contain symlinks, not SQLite
    # sidecars or other mutable state that Nix might open for writing.
    if path != objects:
        for item in path.iterdir():
            info = item.lstat()
            if stat.S_ISDIR(info.st_mode):
                state(item, objects)
            else:
                require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'unsafe store state')


def check(name):
    store = devdsk.prepared(name)
    state(store, store / 'nix/store')
    signal.signal(signal.SIGCHLD, signal.SIG_DFL)
    require(ctypes.CDLL(None).prctl(36, 1, 0, 0, 0) == 0, 'need PR_SET_CHILD_SUBREAPER')
    require(child('test_synthetic', root=store.parent) == MARKER, 'incomplete schema test')
    idle()
    records = []
    for target in ('DevDsk', 'stonebark', 'iso', 'breezora'):
        line = evaluate(store, target)
        require(line.count(b'\n') == 1 and line.endswith(b',"target":"' + target.encode() + b'"}\n'),
                f'incomplete {target} evaluation')
        records.append(line)
    return b''.join(records)


if __name__ == '__main__':
    os.umask(0o077)
    try:
        require(len(sys.argv) == 2 and sys.flags.isolated and sys.executable.startswith('/nix/store/')
                and sys.platform == 'linux' and os.uname().machine == 'x86_64' and os.getuid() == os.geteuid() != 0,
                'usage: ./tools/run python3 -I -B tools/evaluations.py PREPARED_STORE (non-root x86_64 Linux)')
        emit(check(sys.argv[1]))
    except (Failure, OSError, ValueError) as error:
        sys.exit(str(error))
