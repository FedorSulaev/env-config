"""Prepare the fresh single-user Nix store inside a disposable hosted job only."""
import os
from pathlib import Path
import re
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).absolute().parent))
from devdsk import PREFIX
from m1_common import Failure, regular, require, run_process
from test_synthetic import tool


def check_store():
    db = Path('/nix/var/nix/db/db.sqlite')
    regular(db)
    store = Path('/nix/store')
    require(store.is_dir() and not store.is_symlink() and db.stat().st_nlink == 1 and
            all(p.stat().st_uid == os.getuid() and os.access(p, os.W_OK)
                for p in (db, db.parent, store)) and
            not os.path.lexists('/nix/var/nix/daemon-socket/socket'), 'expected job-owned store')


def closure(binary, root, env, readonly):
    options = ('--extra-experimental-features', 'read-only-local-store') if readonly else ()
    uri = 'local?read-only=true' if readonly else 'local'
    result = run_process(binary, *options, '--store', uri, '-qR', root, env=env)
    require(not result.returncode and not result.stderr,
            'immutable query failed' if readonly else 'local query failed')
    paths = result.stdout.split(b'\n')
    require(paths.pop() == b'' and os.fsencode(root) in paths and len(set(paths)) == len(paths) and
            all(re.fullmatch(PREFIX + rb'[A-Za-z0-9+._=-]+', path) for path in paths),
            'invalid runtime closure')
    return set(paths)


def main(args):
    require(len(args) == 3 and args[0] in ('evaluation', 'linux-integration') and
            args[1:] == ['github-hosted', 'true'] and os.getuid() == os.geteuid() != 0,
            'expected non-root hosted runner')
    check_store()
    root = Path(tool('nix')).parents[1]  # Match the wrapper, not its symlink target.
    binary = tool('nix-store')
    require(root.parent == Path('/nix/store') and Path(binary) == root / 'bin/nix-store' and
            Path(tool('nix-instantiate')) == root / 'bin/nix-instantiate', 'inconsistent Nix tools')
    with tempfile.TemporaryDirectory() as home:
        env = dict(HOME=home, TMPDIR=home, NIX_CONF_DIR=home)
        # Let normal Nix close its WAL connection. Never assume that checkpointed it.
        expected = closure(binary, root, env, False)
        require(closure(binary, root, env, True) == expected, 'runtime closure mismatch')
    os.execv(tool('just'), ['just', args[0]])


if __name__ == '__main__':
    try:
        main(sys.argv[1:])
    except Failure as error:
        sys.exit(f'CI runtime: {error}')
    except Exception:
        sys.exit('CI runtime: preparation failed')
