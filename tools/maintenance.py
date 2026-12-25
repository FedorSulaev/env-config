"""Report public release heads without evaluating the repository flake."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).absolute().parent))
import sources
from m1_common import Failure, emit, regular, require, run_process


RELEASES = {
    'nixpkgs': ('NixOS/nixpkgs', 'release-26.11'),
    'home-manager': ('nix-community/home-manager', 'release-26.11'),
    'nix-darwin': ('nix-darwin/nix-darwin', 'nix-darwin-26.11'),
}


def latest(repo, branch, env):
    ref = 'refs/heads/' + branch
    result = run_process('git', '-C', env['HOME'], 'ls-remote', '--exit-code', '--refs',
                         f'https://github.com/{repo}.git', ref, env=env, timeout=30)
    require(not result.returncode and not result.stderr and
            re.fullmatch(rb'[0-9a-f]{40}\t' + re.escape(ref.encode()) + rb'\n', result.stdout),
            f'cannot verify release head for {repo}')
    return result.stdout[:40].decode('ascii')


def digest(value):
    return hashlib.sha256((json.dumps(value, indent=2) + '\n').encode()).hexdigest()


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), 'duplicate prefetch key')
    return obj


def candidate(lock, name, key, repo, rev, env):
    graph = json.loads(sources.project())
    require(graph['root'][name] == key, 'unexpected public edge')
    pin = lock['nodes'][key]['locked']
    current = pin['rev']
    require(current != rev, 'already current')
    result = run_process('nix', '--extra-experimental-features', 'nix-command flakes',
                         'flake', 'prefetch', '--json', '--no-use-registries',
                         f'github:{repo}/{rev}', env=env, timeout=300)
    require(not result.returncode, 'public prefetch failed')
    data = json.loads(result.stdout, object_pairs_hook=unique)
    stamp, nar = data['locked']['lastModified'], data['hash']
    require(type(stamp) is int and 0 < stamp < 253402300800 and isinstance(nar, str),
            'invalid prefetch metadata')
    pin.update(rev=rev, lastModified=stamp, narHash=nar)
    require(data['locked'] == {k: v for k, v in pin.items() if k != 'narHash'},
            'unexpected public pin')
    path = sources.fixed_path(shutil.which('nix-store'), env['HOME'], nar)
    date = datetime.fromtimestamp(stamp, timezone.utc).strftime('%Y%m%d%H%M%S')
    graph['nodes'][key].update(rev=rev, narHash=nar, path=path, lastModified=stamp, lastModifiedDate=date)
    return dict(name=name, node=key, current=current, locked=pin, lock=digest(lock), graph=digest(graph))


def plan(args):
    require(not args or (len(args) == 3 and args[0] == '--candidate' and args[1] in RELEASES
                         and re.fullmatch('[0-9a-f]{40}', args[2])),
            'expected no arguments or --candidate NAME FULL_REVISION')
    regular('flake.lock')
    raw = Path('flake.lock').read_bytes()
    require(hashlib.sha256(raw).hexdigest() == sources.LOCK, 'unreviewed flake.lock')
    lock = json.loads(raw)
    require(digest(lock) == sources.LOCK, 'unexpected lock encoding')
    nodes = lock['nodes']
    report = {}
    with tempfile.TemporaryDirectory() as home:
        env = dict(PATH=os.environ['PATH'], HOME=home, TMPDIR=home, GIT_CONFIG_NOSYSTEM='1',
                   GIT_TERMINAL_PROMPT='0', GIT_CEILING_DIRECTORIES=str(Path(home).parent))
        for name, (repo, branch) in RELEASES.items():
            if args and name != args[1]:
                continue
            key = nodes[lock['root']]['inputs'][name]
            node = nodes[key]
            owner, project = repo.split('/')
            origin = dict(type='github', owner=owner, repo=project)
            require(node['original'] == dict(origin, ref=branch) and
                    all(node['locked'][k] == v for k, v in origin.items()), 'unexpected release source')
            head = latest(repo, branch, env)
            if args:
                require(head == args[2], 'release head changed')
                return candidate(lock, name, key, repo, head, env)
            report[name] = dict(current=node['locked']['rev'], head=head)
    return report


if __name__ == '__main__':
    try:
        emit(json.dumps(plan(sys.argv[1:]), indent=2) + '\n')
    except Failure as error:
        sys.exit(str(error))
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        sys.exit('invalid maintenance data or environment')
