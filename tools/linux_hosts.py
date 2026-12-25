"""Build and query only the freshly evaluated synthetic Stonebark hosts file."""
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

sys.path.insert(0, 'tools')
import devdsk
from diagnostics import abort, step
from m1_common import (Failure, ProcessCloseFailure, capture, emit, preserve, regular, require, run_process,
                       status, validating_output)
from test_synthetic import tool


NAMES = [service + b'.example.invalid' for service in (b'budget', b'files', b'agent')]


def closure_paths(listing):
    require(listing.endswith(b'\n'), 'short closure')
    paths = listing[:-1].split(b'\n')
    require(all(re.fullmatch(devdsk.PREFIX + rb'[A-Za-z0-9+._=-]+', p) for p in paths)
            and len(set(paths)) == len(paths), 'invalid closure')
    return paths


def mounts(store, root, listing, data):
    graph = json.loads(data)
    require(isinstance(graph, dict) and (json.dumps(graph, separators=(',', ':')) + '\n').encode() == data,
            'invalid resolver graph')
    paths = closure_paths(listing)
    require({p.decode() for p in paths} == graph.keys(), 'invalid closure')
    seen, todo, args = set(), {root}, []
    while todo:
        path = todo.pop()
        entry = graph.get(path)
        refs = entry.get('references') if isinstance(entry, dict) else None
        require(isinstance(refs, list) and all(isinstance(p, str) and p in graph for p in refs)
                and len(set(refs)) == len(refs), 'invalid resolver references')
        seen.add(path)
        todo.update(set(refs) - seen)
        physical = store / path[1:]
        require(stat.S_ISDIR(physical.lstat().st_mode) and physical.resolve(strict=True) == physical,
                'indirect resolver path')
        args.extend(['--ro-bind', physical, path])
    require(seen == graph.keys(), 'unrelated resolver path')
    return args


class BackendAnswer(Failure):
    """Only a complete lookup of the deliberately wrong budget address."""


def answer(result, name):
    if result.returncode or result.stderr:
        raise Failure('lookup failed', reason=status(result))
    suffix = rb'[ \t]+' + re.escape(name) + rb'\n'
    if name == NAMES[0] and re.fullmatch(rb'192\.0\.2\.21' + suffix, result.stdout):
        raise BackendAnswer('unexpected answer for budget.example.invalid: 192.0.2.21')
    require(re.fullmatch(rb'192\.0\.2\.10' + suffix, result.stdout), f'unexpected answer for {name.decode()}')


def lookups(bindings, root, hosts):
    def lookup(name, data, check):
        with preserve(os.fdopen(os.memfd_create('hosts'), 'wb', buffering=0)) as stream:
            require(stream.write(data) == len(data) and stream.seek(0) == 0, 'short hosts write')
            fd = stream.fileno()
            # getent runs alone. Make it namespace PID 1 so Bubblewrap waits
            # for it directly instead of orphaning a namespace reaper.
            try:
                result = run_process(tool('bwrap'), '--unshare-user', '--unshare-net', '--unshare-pid', '--as-pid-1',
                                     '--unshare-ipc', '--unshare-uts', '--disable-userns', '--cap-drop', 'ALL',
                                     '--new-session', '--die-with-parent', '--chdir', '/', *bindings,
                                     '--ro-bind-data', str(fd), '/etc/hosts', '--', root + '/bin/getent',
                                     '-s', 'files', 'hosts', name, pass_fds=(fd,), env={}, timeout=5)
            except ProcessCloseFailure as error:
                check(error.result, name)
                raise error.close_error from None  # Expected absence still requires a clean close.
            check(result, name)

    def absent(missing, _name):
        if (missing.returncode, missing.stdout, missing.stderr) != (2, b'', b''):
            reason = status(missing) if missing.returncode != 2 else 'stderr' if missing.stderr else 'invalid'
            raise Failure('expected missing entry', reason=reason)

    def wrong(result, name):
        try:
            answer(result, name)
        except BackendAnswer:
            pass
        else:
            raise Failure('accepted wrong budget address')

    budget = NAMES[0]
    with step('lookup-absent'):
        lookup(budget, b'127.0.0.1 localhost\n', absent)
    with step('lookup-wrong'):
        lookup(budget, b'192.0.2.21 ' + budget + b'\n', wrong)
    with step('lookup'):
        for name in NAMES:
            lookup(name, hosts, answer)


def read_hosts(path):
    regular(path)
    info = path.lstat()
    require(info.st_nlink == 1 and 0 < info.st_size <= 65536, 'invalid hosts output')
    hosts = path.read_bytes()
    require(len(hosts) == info.st_size, 'short hosts read')
    return hosts


def check(name):
    with step('prepared'):
        store = devdsk.prepared(name)
    require(not os.stat(tool('bwrap')).st_mode & (stat.S_ISUID | stat.S_ISGID), 'need rootless bwrap')
    target = 'stonebark-hosts'
    data = devdsk.record(store, devdsk.evaluate(name, target), target)
    paths = json.loads(data)
    output, resolver = paths['output'], paths['getent']
    home = tempfile.mkdtemp(prefix='linux.', dir=store.parent)

    def nix(*args):
        return validating_output(capture, tool('nix'), '--extra-experimental-features', 'nix-command', '--quiet',
                                 '--store', store, '--option', 'builders', '', '--option', 'substituters', '',
                                 '--option', 'sandbox', 'true', '--option', 'sandbox-fallback', 'false',
                                 '--option', 'sandbox-paths', '', '--option', 'download-attempts', '1',
                                 '--option', 'require-sigs', 'true', '--max-jobs', '1', '--cores', '1', *args,
                                 env=dict(HOME=home, TMPDIR=home, NIX_CONF_DIR=home))

    deps = paths['stdenvNoCC'], resolver
    with step('dependencies'), nix('copy', '--from', 'https://cache.nixos.org', *deps) as out:
        require(not out, 'unexpected copy output')
    with step('signatures'), nix('--offline', 'store', 'verify', '-r', '--sigs-needed', '1', *deps) as out:
        require(not out, 'unexpected verify output')
    with step('build'):
        require(Path(output).name not in os.listdir(store / 'nix/store'), 'preexisting hosts output')
        with nix('--offline', 'build', '--no-link', '--print-out-paths', paths['drvPath'] + '^out') as out:
            require(out == (output + '\n').encode(), 'unexpected build output')
    with step('hosts-file'):
        hosts = read_hosts(store / output[1:])
    with step('closure'):
        with nix('--offline', 'path-info', '-r', resolver) as listing:
            closure_paths(listing)
        with nix('--offline', 'path-info', '-r', '--json', '--json-format', '1', resolver) as graph:
            bindings = mounts(store, resolver, listing, graph)
    lookups(bindings, resolver, hosts)
    emit(report(data, out))


def report(data, out):
    return (data + b'built: ' + out + b'budget controls: absent (2), rejected 192.0.2.21\n' +
            b''.join(name + b' -> 192.0.2.10\n' for name in NAMES))


if __name__ == '__main__':
    os.umask(0o077)
    try:
        require(len(sys.argv) == 2 and sys.flags.isolated and sys.executable.startswith('/nix/store/')
                and sys.platform == 'linux' and os.uname().machine == 'x86_64' and os.getuid() == os.geteuid() != 0,
                'usage: ./tools/run python3 -I -B tools/linux_hosts.py PREPARED_STORE (non-root x86_64 Linux)')
        with step('hosts', 'stonebark-hosts'):
            check(sys.argv[1])
    except Exception as error:
        abort(error)
