"""Evaluate synthetic DevDsk, Stonebark, ISO or Breezora derivations without building them."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

sys.path.insert(0, 'tools')
import sources
from diagnostics import abort, step
from m1_common import (Failure, ProcessCloseFailure, capture, emit, regular, require, run_process, status,
                       store_location, tracked, validating_output)
from test_synthetic import FILES, tool


def prepared(name):
    store = Path(name)
    try:
        require(re.fullmatch(r'(/[A-Za-z0-9_.-]+)+', name) and str(store) == name and
                str(store.parent) == os.environ.get('TMPDIR') and '..' not in store.parts and
                store.parts[1] not in ('nix', 'dev', 'proc', 'sys'), 'path')
        store_location(store)
        marker = store / '.fixture-store'
        regular(marker)
        for path in (store.parent, store):
            info = path.lstat()
            require(info.st_uid == os.getuid() and info.st_mode & 0o777 == 0o700, 'private')
        info = marker.lstat()
        require(info.st_nlink == 1 and not info.st_size and '.fixture-store.pending' not in os.listdir(store),
                'marker')
        db = store / 'nix/var/nix/db/db.sqlite'
        regular(db)
        require(db.lstat().st_size and db.lstat().st_nlink == 1 and
                stat.S_ISDIR((store / 'nix/store').lstat().st_mode), 'database')
    except (Failure, OSError):
        raise Failure('invalid prepared store') from None
    return store


def inventory(store, pins):
    root = store / 'nix/store'
    expected = {Path(p).name for p in pins} | {'.links'}
    require(set(os.listdir(root)) == expected and
            all(stat.S_ISDIR((root / p).lstat().st_mode) for p in expected) and
            not os.listdir(root / '.links'), 'unexpected physical store inventory')


PREFIX = rb'/nix/store/[0123456789abcdfghijklmnpqrsvwxyz]{32}-'


def isolated(store, home, *cmd, source=None):
    env = dict(HOME=str(home), NIX_CONF_DIR=str(home), TMPDIR=str(home))
    # Query the pinned runtime read-only. Don't grant the evaluator the host store.
    rules = ['--landlock-access', 'fs:read-file,read-dir,execute,write-file,remove-file,remove-dir,'
             'make-dir,make-reg,make-sym,make-fifo,make-char,make-block,make-sock,refer,truncate']
    with step('runtime'), validating_output(
            capture, tool('nix-store'), '--extra-experimental-features', 'read-only-local-store',
            '--store', 'local?read-only=true', '-qR', Path(cmd[0]).parents[1], env=env) as runtime:
        for path in runtime.splitlines():
            require(re.fullmatch(PREFIX + rb'[A-Za-z0-9+._=-]+', path), 'unexpected runtime path')
            rules.extend(['--landlock-rule', f'path-beneath:read-file,read-dir,execute:{path.decode()}'])
    for path in ('/proc/self/maps', '/proc/stat', '/dev/null'):
        rules.extend(['--landlock-rule', f'path-beneath:read-file:{path}'])
    if source:
        rules.extend(['--landlock-rule', f'path-beneath:read-file,read-dir:{source}'])
    for path in (home, store):
        rules.extend(['--landlock-rule', 'path-beneath:read-file,read-dir,write-file,make-reg,'
                      f'make-dir,remove-file,remove-dir,truncate,refer,make-sym:{path}'])
    trace = Path(tempfile.mkdtemp(dir=home.parent)) / 'network'
    try:
        result = run_process(tool('unshare'), '-Ucn', tool('strace'), '-f', '-qq', '--seccomp-bpf',
                             '--kill-on-exit', '-o', trace, '-e', 'trace=%network', '-e', 'inject=socket:error=EPERM',
                             tool('setpriv'), '--nnp', *rules, *cmd, env=env)
    except ProcessCloseFailure as error:
        check_trace(trace, error.result)
        error.trace = 'valid'
        raise
    check_trace(trace, result)
    return result


def check_trace(trace, result):
    try:
        regular(trace)
        info = trace.lstat()
        require(info.st_nlink == 1 and not info.st_size and trace.read_bytes() == b'', 'network trace failed')
    except (Failure, OSError) as error:
        raise Failure('network trace failed', reason=status(result), trace='invalid') from error


def derivation(data, target):
    names = {
        'breezora': rb'darwin-system-[0-9]{2}\.[0-9]{2}\.[0-9a-f]{7}',
        'DevDsk': rb'home-manager-generation',
        'stonebark': rb'nixos-system-test-node-[0-9]{2}\.[0-9]{2}\.[0-9]{8}\.[0-9a-f]{7}',
        'stonebark-hosts': rb'hosts',
        'iso': rb'nixos-minimal-[0-9]{2}\.[0-9]{2}\.[0-9]{8}\.[0-9a-f]{7}-x86_64-linux\.iso',
    }
    require(target in names, 'unsupported target')
    system = b'aarch64-darwin' if target == 'breezora' else b'x86_64-linux'
    extra = b''
    if target == 'stonebark-hosts':
        extra = (rb'"getent":"' + PREFIX + rb'getent-glibc-[0-9]{1,3}\.[0-9]{1,3}-[0-9]{1,4}",'
                 rb'"output":"' + PREFIX + rb'hosts",'
                 rb'"stdenvNoCC":"' + PREFIX + rb'stdenv-linux-no-cc",')
    match = re.fullmatch(rb'\{"drvPath":"(' + PREFIX + names[target] + rb'\.drv)",' + extra +
                         rb'"system":"' + system + rb'","target":"' + target.encode() + rb'"\}\n', data)
    require(match, f'unexpected {target} result')
    return match[1][1:].decode()


def record(store, data, target='DevDsk'):
    path = store / derivation(data, target)
    regular(path)
    info = path.lstat()
    require(info.st_size and info.st_nlink == 1, 'invalid local derivation')
    return data


# The pinned installer sets initialHashedPassword alongside the synthetic
# hashedPassword. Match the complete diagnostic, including the fixture values.
ISO_WARNING = b"""evaluation warning: The user 'root' has multiple of the options
                    `initialHashedPassword`, `hashedPassword`, `initialPassword`, `password`
                    & `hashedPasswordFile` set to a non-null value.

                    If multiple of these password options are set at the same time then a
                    specific order of precedence is followed, which can lead to surprising
                    results. The order of precedence differs depending on whether the
                    {option}`users.mutableUsers` option is set.

                    If the option {option}`users.mutableUsers` is
                    `true`, then the order of precedence is as shown
                    below, where values on the left are overridden by values on the right:
                    {option}`initialHashedPassword` -> {option}`initialPassword` -> {option}`hashedPassword` -> {option}`password` -> {option}`hashedPasswordFile`

                    The values of these options are:
                    * users.users."root".hashedPassword: "!"
                    * users.users."root".hashedPasswordFile: null
                    * users.users."root".password: null
                    * users.users."root".initialHashedPassword: ""
                    * users.users."root".initialPassword: null
"""


def positive(result, target):
    expected = ISO_WARNING if target == 'iso' else b''
    if result.returncode or result.stderr != expected:
        raise Failure('evaluation failed', reason=status(result), trace='valid')
    return result.stdout


def rejected(result, target='DevDsk'):
    expected = {
        'breezora': ('The option `nix.buildMachines."[definition 1-entry 1]".hostName\' was accessed '
                     'but has no value defined. Try setting the option.'),
        'DevDsk': 'DevDsk: expected wrong-platform, got x86_64-linux',
        'stonebark': 'stonebark: expected forceSSL=false, got true',
        'stonebark-hosts': ('stonebark-hosts: expected 192.0.2.21 budget.example.invalid, '
                            'got 192.0.2.10 budget.example.invalid'),
        'iso': 'iso: expected zstd -Xcompression-level 4, got zstd -Xcompression-level 3',
    }

    def unique(pairs):
        require(len(dict(pairs)) == len(pairs), 'duplicate diagnostic field')
        return dict(pairs)

    require(result.returncode == 1 and not result.stdout and result.stderr.endswith(b'\n'),
            'expected a Nix rejection')
    active = set()
    errors = []
    for line in result.stderr[:-1].split(b'\n'):
        require(line.startswith(b'@nix '), 'unexpected diagnostic')
        row = json.loads(line[5:].decode(), object_pairs_hook=unique)
        require(isinstance(row, dict), 'invalid record')
        if row.get('action') == 'start':
            require(row.keys() == {'action', 'id', 'level', 'parent', 'type', 'text'} and
                    all(type(row[k]) is int and row[k] >= 0 for k in ('id', 'level', 'parent', 'type'))
                    and isinstance(row['text'], str) and row['id'] not in active, 'invalid start')
            active.add(row['id'])
        elif row.get('action') == 'stop':
            require(row.keys() == {'action', 'id'} and type(row['id']) is int and row['id'] in active,
                    'invalid stop')
            active.remove(row['id'])
        else:
            require(row.keys() == {'action', 'level', 'msg', 'raw_msg', 'file', 'line', 'column'} and
                    row['action'] == 'msg' and type(row['level']) is int and row['level'] == 0 and
                    isinstance(row['msg'], str) and row['msg'] and
                    all(row[k] is None for k in ('file', 'line', 'column')), 'invalid error')
            errors.append(row['raw_msg'])
    require(not active and target in expected and errors == [expected[target]],
            'unexpected evaluation diagnostic')
    return True


TARGET_FILES = {
    'breezora': {
        'common/utility/host-spec.nix', 'hosts/breezora/breezora.nix',
        'hosts/breezora/breezora-home-manager.nix', 'hosts/common/home-manager/modules/alacritty.toml',
        'hosts/common/home-manager/modules/tmux-module/tmux-breezora.nix',
        'hosts/common/home-manager/modules/tmux-module/tmux-session-envconfig.sh',
        'hosts/common/home-manager/modules/tmux-module/tmux-session-selfhost.sh',
    },
    'iso': {'hosts/iso/iso.nix', 'common/users/user-primary.nix',
            'common/core/core.nix', 'common/utility/host-spec.nix'},
    'DevDsk': {'hosts/dev-dsk/dev-dsk-home-manager.nix',
               'hosts/common/home-manager/modules/tmux-module/tmux-dev-dsk.nix'},
    'stonebark': {
        'common/utility/host-spec.nix', 'hosts/common/disks/host-disk.nix',
        'hosts/common/home-manager/modules/alacritty-gnome.toml',
        'hosts/stonebark/stonebark.nix', 'hosts/stonebark/stonebark-home.nix',
        'hosts/stonebark/hermes.nix', 'hosts/stonebark/hardware-configuration.nix',
        'hosts/stonebark/libvirt/pools.nix', 'hosts/stonebark/gatus.nix',
        'hosts/stonebark/homebox.nix',
        'hosts/stonebark/nextcloud-cron.nix', 'hosts/stonebark/nextcloud_cron.py',
        'hosts/stonebark/nextcloud-office.nix',
        'hosts/stonebark/restic.nix', 'hosts/stonebark/restic.py', 'hosts/stonebark/restore.py',
        'hosts/stonebark/validation.nix', 'tools/packages.nix',
        'tests/synthetic/stonebark-services.nix', 'tests/synthetic/stonebark-hermes.nix',
    },
}
TARGET_FILES['stonebark-hosts'] = TARGET_FILES['stonebark']


def snapshot(src, graph, target='DevDsk'):
    require(target in TARGET_FILES, 'unsupported target')
    paths = tracked()
    names = {'flake.nix', 'modules/flake-compat.nix', 'modules/shared/lib.nix',
             'tests/synthetic/evaluate.nix', *map(str, FILES), *TARGET_FILES[target]}
    require(names.issubset(paths) and len(paths) == len(set(paths)), 'incomplete or ambiguous index')
    if target != 'iso':
        names.update(p for p in paths if p.startswith('hosts/common/home-manager/')
                     and p.endswith(('.nix', '.lua')) and not p.endswith(('/tmux-breezora.nix', '/tmux-dev-dsk.nix')))
    for name in sorted(names):
        regular(name)
        path = Path(name)
        info = path.lstat()
        require(info.st_nlink == 1, 'unsafe source')
        data = path.read_bytes()
        require(len(data) == info.st_size, 'incomplete source')
        if name == 'flake.nix':
            # Keep the actual output function, not the input declarations.
            marker = b'\n  outputs =\n'
            require(data.count(marker) == 1, 'unexpected root flake')
            data = b'{' + marker + data.partition(marker)[2]
        dest = src / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        require(dest.write_bytes(data) == len(data), 'short snapshot write')
    if target == 'iso':
        # user-primary.nix reads this relative path. Never copy a checkout key.
        (src / 'common/users/authorized-key.pub').touch(exist_ok=False)
    require((src / 'tests/synthetic/public.json').write_bytes(graph) == len(graph), 'short graph write')


EXPR = '''
  { path, narHash, target, negative }:
  let src = builtins.fetchTree { type = "path"; inherit path narHash; };
  in import (src + "/tests/synthetic/evaluate.nix") target negative
'''


def evaluate(name, target='DevDsk'):
    require(target in TARGET_FILES, 'unsupported target')
    with step('evaluate', target):
        return _evaluate(name, target)


def _evaluate(name, target):
    with step('prepared'):
        store = prepared(name)
        tempfile.tempdir = str(store.parent)
    with step('projection'):
        graph = sources.project()
        require(hashlib.sha256(graph).hexdigest() == sources.GRAPH, 'unexpected public graph')
        pins = {n['path']: n['narHash'] for n in json.loads(graph)['nodes'].values()}
    with step('inventory'):
        inventory(store, pins)
    with step('snapshot'):
        work = Path(tempfile.mkdtemp(prefix='devdsk.', dir=store.parent))
        src = work / 'source'
        snapshot(src, graph, target)
    opts = ['--store', store, '--option', 'builders', '', '--option', 'max-jobs', '0',
            '--option', 'substituters', '', '--option', 'substitute', 'false',
            '--option', 'allow-import-from-derivation', 'false']

    @contextmanager
    def run(operation, *cmd, source=None):
        close = None
        with step(operation):
            try:
                result = isolated(store, Path(tempfile.mkdtemp(dir=work)), *cmd, source=source)
            except ProcessCloseFailure as error:
                if error.trace != 'valid':  # Runtime query, not the isolated command.
                    raise
                result, close = error.result, error.close_error
        # An expected ISO warning or negative exit must not mask a close error.
        with step(operation, trace='valid'):
            yield result
            if close is not None:
                raise close

    @contextmanager
    def nix(operation, *args, source=None):
        with run(operation, tool('nix'), '--extra-experimental-features', 'nix-command', '--offline',
                 *opts, *args, source=source) as result:
            if result.returncode or result.stderr:
                raise Failure('store command failed', reason=status(result))
            yield result.stdout

    with nix('path-info', 'path-info', '--all', '--json', '--json-format', '1') as data:
        info = json.loads(data)
        require({k: v['narHash'] for k, v in info.items()} == pins, 'unexpected store inventory')
    with nix('verify', '--quiet', 'store', 'verify', '--all', '--no-trust') as out:
        require(not out, 'unexpected verification output')
    with nix('add', 'store', 'add', '--name', 'source', src, source=src) as path:
        require(re.fullmatch(PREFIX + b'source\n', path), 'invalid snapshot path')
    with nix('hash', 'hash', 'path', src, source=src) as nar:
        require(re.fullmatch(rb'sha256-[A-Za-z0-9+/]{43}=\n', nar), 'invalid snapshot hash')
    cmd = [tool('nix-instantiate'), *opts, '--extra-experimental-features', 'flakes',
           '--pure-eval', '--restrict-eval', '--option', 'allowed-uris', 'path:/nix/store',
           '--eval', '--read-write-mode', '--strict', '--json', '--expr', EXPR,
           '--argstr', 'path', path[:-1], '--argstr', 'narHash', nar[:-1],
           '--argstr', 'target', target, '--arg', 'negative']
    with run('positive', *cmd, 'false') as result:
        data = record(store, positive(result, target), target)
    with run('negative', *cmd, 'true', '--log-format', 'internal-json') as result:
        if result.returncode != 1:
            raise Failure('missing rejection', reason=status(result))
        require(rejected(result, target), 'missing rejection')
    return data


if __name__ == '__main__':
    os.umask(0o077)
    try:
        require(len(sys.argv) in (2, 3) and sys.flags.isolated and sys.executable.startswith('/nix/store/')
                and os.getuid() and os.uname().machine == 'x86_64' and sys.platform == 'linux',
                'use ./tools/run python3 -I -B tools/devdsk.py PREPARED_STORE '
                '[DevDsk|stonebark|stonebark-hosts|iso|breezora] on x86_64 Linux')
        emit(evaluate(*sys.argv[1:]))
    except Exception as error:
        abort(error)
