"""Populate a fresh diverted store from the reviewed public manifest."""
from contextlib import closing
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import sys
import tempfile

sys.path.insert(0, 'tools')
import archive_cache
import sources
from diagnostics import abort, step
from m1_common import Failure, capture, preserve, regular, require, store_location, validating_output


def validate_destination(name):
    root = os.environ.get('TMPDIR', '')
    store = Path(name)
    require(re.fullmatch(r'(/[A-Za-z0-9_.-]+)+', name) and str(store) == name and
            str(store.parent) == root and '..' not in store.parts and
            store.parts[1] not in ('nix', 'dev', 'proc', 'sys'), 'unsupported store path')
    for parent in reversed(store.parents):
        info = parent.lstat()
        require(stat.S_ISDIR(info.st_mode), 'indirect scratch path')
    require(info.st_uid == os.getuid() and info.st_mode & 0o777 == 0o700, 'need private TMPDIR')
    return store


def destination(name, cache=None):
    store = validate_destination(name)
    if cache is not None:
        archive_cache.validate(cache, store.parent)
    store_location(store)
    store.mkdir(mode=0o700)
    return store


def download(node, archive):
    # This single-threaded CLI owns SIGALRM. Both ignore and block survive exec.
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGALRM})
    signal.alarm(120)
    try:
        # Never hand a network URL to a redirecting client.
        with preserve(closing(http.client.HTTPSConnection('codeload.github.com', timeout=30))) as client:
            client.request('GET', f"/{node['repo']}/tar.gz/{node['rev']}")
            with preserve(closing(client.getresponse())) as response:
                require(response.status == 200, f'archive HTTP {response.status}')
                length = response.length
                while block := response.read(1024 * 1024):
                    require(archive.tell() + len(block) <= archive_cache.MAX_ARCHIVE, 'archive too large')
                    archive.write(block)
                require(archive.tell() and length in (None, archive.tell()), 'incomplete archive')
                archive.flush()
    finally:
        signal.alarm(0)


def prepare(name, cache=None):
    with step('destination'):
        store = destination(name, cache)
    with step('projection'):
        data = sources.project()
        require(hashlib.sha256(data).hexdigest() == sources.GRAPH, 'unexpected public graph')
        nodes = json.loads(data)['nodes'].values()
        tool = shutil.which('nix')
        require(tool and tool.startswith('/nix/store/'), 'expected pinned nix')
        home = store / 'home'
        home.mkdir(mode=0o700)

    def nix(*args):
        return validating_output(capture, tool, '--extra-experimental-features', 'nix-command', '--store', store,
                                 '--option', 'builders', '', '--option', 'substituters', '',
                                 '--option', 'download-attempts', '1', '--offline', *args,
                                 env=dict(HOME=str(home), NIX_CONF_DIR=str(home), TMPDIR=str(home)))

    with step('download'), preserve(archive_cache.session(cache)) as fd:
        for node in nodes:
            with preserve(tempfile.NamedTemporaryFile(dir=home, suffix='.tar.gz')) as archive, \
                    preserve(archive_cache.acquire(fd, node, archive, download)), step('import'), \
                    nix('store', 'prefetch-file', '--json', '--name', 'source', '--unpack',
                        '--expected-hash', node['narHash'], Path(archive.name).as_uri()) as result:
                expected = dict(hash=node['narHash'], storePath=node['path'])
                require(result == (json.dumps(expected, separators=(',', ':')) + '\n').encode(),
                        'unexpected prefetch result')

    with step('inventory'):
        db = store / 'nix/var/nix/db/db.sqlite'
        regular(db)
        require(db.stat().st_size, 'empty local database')
        for path in [store / 'nix/store', *(store / n['path'][1:] for n in nodes)]:
            require(stat.S_ISDIR(path.lstat().st_mode), 'expected direct store directory')
        with nix('path-info', '--all') as actual:
            require(sorted(actual.splitlines(True)) == sorted((n['path'] + '\n').encode() for n in nodes),
                    'unexpected store inventory')
    # Check contents, not signatures: the reviewed NAR hashes are the trust anchor.
    with step('verify-pins'), nix('--quiet', 'store', 'verify', '--all', '--no-trust') as out:
        require(not out, 'unexpected verification output')

    if cache is not None:
        from devdsk import inventory
        with step('inventory'):
            inventory(store, {n['path'] for n in nodes})

    # Never replace the final name. Two links do not count as completion.
    with step('marker'):
        pending = store / '.fixture-store.pending'
        pending.touch(mode=0o600, exist_ok=False)
        os.link(pending, store / '.fixture-store', follow_symlinks=False)
        pending.unlink()


if __name__ == '__main__':
    try:
        require(len(sys.argv) == 2 or (len(sys.argv) == 4 and sys.argv[2] == '--archive-cache'),
                'usage: prepare.py NEW_ABSOLUTE_DIR [--archive-cache ABSOLUTE_DIR]')
        # Don't let the projection fall back to a shared temporary directory.
        tempfile.tempdir = os.environ.get('TMPDIR')
        prepare(sys.argv[1], sys.argv[3] if len(sys.argv) == 4 else None)
    except Exception as error:
        if isinstance(error, Failure) and str(error) == 'archive HTTP 429':
            sys.exit('archive HTTP 429')
        abort(error)
