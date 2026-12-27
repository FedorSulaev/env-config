"""Check only the local synthetic schema, never a system flake."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile

sys.path.insert(0, 'tools')
from m1_common import Failure, emit, regular, require, run_process


TEST = Path('tests/synthetic')
INPUT = TEST / 'input/flake.nix'
SOUL = TEST / 'input/marker.txt'
SOPS = TEST / 'input/sops/test-node.enc.yaml'
ISO = Path('hosts/iso/users/isouser.nix')
FILES = (INPUT, TEST / 'with-input.nix', SOUL, SOPS, ISO)
MARKER = b'"synthetic-v1"\n'
SCHEMA_ERRORS = {(stage + '\n').encode(): stage for stage in (
    'namespace denied', 'namespace creation', 'uid mapping', 'gid mapping', 'setgroups',
    'child exec', 'unshare unknown', 'ptrace', 'strace', 'Landlock', 'setpriv',
    'network trace', 'schema evaluation', 'schema stderr', 'schema marker', 'schema rejection',
)}
PROBE = '''
  assert builtins.getEnv "SYNTHETIC_CANARY" == "";
  (import <test/with-input.nix>) { public = true; }
    (inputs: assert inputs.public; inputs.env-secrets.fixtureId)
'''
REJECT = '(import <test/with-input.nix>) {} (_: throw "callback reached")'


@contextmanager
def private():
    root = Path(os.environ['TMPDIR'])
    info = root.lstat()
    require(root.is_absolute() and root.resolve(strict=True) == root and stat.S_ISDIR(info.st_mode)
            and info.st_uid == os.getuid() and not info.st_mode & 0o077, 'need private absolute TMPDIR')
    path = Path(tempfile.mkdtemp(dir=root, prefix='schema.'))
    before = path.lstat()
    # On exceptional exit a descendant could still be alive. Leave scratch for inspection.
    yield path
    require(os.path.samestat(before, path.lstat()) and shutil.rmtree.avoids_symlink_attacks,
            'unsafe scratch cleanup')
    shutil.rmtree(path)
    require(path.name not in os.listdir(root), 'incomplete cleanup')


def tool(name):
    path = shutil.which(name)
    require(path and path.startswith('/nix/store/'), f'expected pinned {name}')
    return path


def unshare_stage(result):
    # util-linux 2.42.4: unshare(), map_id/setgroups_control, then errexec.
    # Match the entire diagnostic and status, never a keyword or arbitrary path.
    unknown = 'unshare unknown'
    if result.stdout:
        return unknown
    message, _, error = result.stderr.rpartition(b': ')
    denied = (b'Operation not permitted\n', b'Permission denied\n')
    missing = b'No such file or directory\n'
    if result.returncode == 1:
        if message == b'unshare: unshare failed':
            if error == b'Operation not permitted\n':
                return 'namespace denied'
            if error in (*denied, b'Invalid argument\n', b'No space left on device\n', b'Cannot allocate memory\n'):
                return 'namespace creation'
        maps = ((b'uid_map', 'uid mapping'), (b'gid_map', 'gid mapping'), (b'setgroups', 'setgroups'))
        for name, stage in maps:
            if message == b'unshare: cannot open /proc/self/' + name:
                # setgroups_control silently accepts a missing control file.
                if error in (*denied, b'Read-only file system\n') or (name != b'setgroups' and error == missing):
                    return stage
            if message == b'unshare: write failed /proc/self/' + name and error in (*denied, b'Invalid argument\n'):
                return stage
    elif message == b'unshare: failed to execute ' + os.fsencode(result.args[2]):
        if ((result.returncode == 127 and error == missing) or
                (result.returncode == 126 and error in (*denied, b'Exec format error\n'))):
            return 'child exec'
    return unknown


def evaluate(root, expression):
    rules = ['--landlock-access', 'fs:read-file,read-dir,execute,write-file,remove-file,remove-dir,'
             'make-dir,make-reg,make-sym,make-fifo,make-char,make-block,make-sock,refer,truncate',
             '--landlock-rule', 'path-beneath:read-file,read-dir,execute:/nix/store']
    for path in FILES:
        regular(root / path)
    for path in ('/proc/self/maps', '/proc/stat', '/dev/null', *FILES):
        rules.extend(['--landlock-rule', f'path-beneath:read-file:{root / path}'])
    with private() as home:
        trace = home / 'network'
        result = run_process(
            tool('unshare'), '-Ucn', tool('strace'), '-f', '-qq', '-o', trace,
            '-e', 'trace=%network', '-e', 'inject=socket:error=EPERM', tool('setpriv'),
            '--nnp', *rules, tool('nix-instantiate'), '--log-format', 'internal-json',
            '--store', 'dummy://', '--eval', '--strict', '--json', '--restrict-eval',
            '--option', 'allowed-uris', '', '--option', 'allow-import-from-derivation', 'false',
            '--option', 'substituters', '', '--option', 'experimental-features', '',
            '-I', f'test={root / TEST}', '-I', f'iso={root / ISO}', '--expr', expression,
            env=dict(HOME=str(home), NIX_CONF_DIR=str(home), TMPDIR=str(home)))
        # A failed launcher may not have created a trace. Report only fixed
        # stages; never return a result (even a negative control) without proof.
        if result.returncode:
            err = result.stderr
            if err.startswith(b'unshare:'):
                raise Failure(unshare_stage(result))
            if err.startswith((b'strace:', os.fsencode(tool('strace')) + b':')):
                message = err.partition(b': ')[2]
                raise Failure('ptrace' if message.startswith((b'ptrace', b'test_ptrace', b'PTRACE_')) else 'strace')
            if err.startswith(b'setpriv:'):
                message = err.partition(b': ')[2]
                landlock = (b'landlock_', b'adding landlock rule', b'could not open file for landlock',
                            b'disallow granting new privileges for landlock', b'invalid landlock rule',
                            b'could not parse landlock fs access')
                raise Failure('Landlock' if message.startswith(landlock) else 'setpriv')
        try:
            regular(trace)
            info = trace.lstat()
            require(info.st_nlink == 1 and not info.st_size and trace.read_bytes() == b'', 'network trace')
        except (Failure, OSError):
            raise Failure('network trace') from None
    return result


def positive(root):
    r = evaluate(root, PROBE)
    require(r.returncode == 0, 'schema evaluation')
    require(not r.stderr, 'schema stderr')
    require(r.stdout == MARKER, 'schema marker')
    return r.stdout


def rejection(root, expression=REJECT):
    # No generic nonzero exit, incidental diagnostic or callback error counts.
    r = evaluate(root, expression)
    require(r.returncode == 1 and not r.stdout and r.stderr.startswith(b'@nix ')
            and r.stderr.endswith(b'\n') and r.stderr.count(b'\n') == 1, 'schema rejection')

    def unique(pairs):
        require(len(dict(pairs)) == len(pairs), 'duplicate diagnostic field')
        return dict(pairs)

    msg = json.loads(r.stderr[5:].decode(), object_pairs_hook=unique)
    require(isinstance(msg, dict) and msg.keys() == {'action', 'level', 'msg', 'raw_msg', 'file', 'line', 'column'}
            and msg['action'] == 'msg' and type(msg['level']) is int and msg['level'] == 0
            and isinstance(msg['msg'], str) and msg['msg']
            and (msg['file'] is None or isinstance(msg['file'], str))
            and all(msg[k] is None or type(msg[k]) is int for k in ('line', 'column'))
            and isinstance(msg['raw_msg'], str), 'unexpected evaluation diagnostic')
    return re.sub(r'\x1b\[[0-9;]*m', '', msg['raw_msg'])


def suite():
    os.environ['SYNTHETIC_CANARY'] = 'not-a-credential'
    marker = positive(Path.cwd())
    with private() as root:
        for path in FILES:
            regular(path)
            (root / path.parent).mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, root / path)
            require((root / path).read_bytes() == path.read_bytes(), 'incomplete fixture copy')
        require(positive(root) == MARKER, 'incomplete standalone check')
        duplicate = REJECT.replace('{}', '{ env-secrets = throw "forced preexisting input"; }')
        require(rejection(root, duplicate) == 'unexpected env-secrets input', 'schema rejection')
        canary = root / TEST / 'canary'
        canary.write_bytes(b'synthetic-v1')
        for path, old, new, expected in (
            (INPUT, 'tools = [ ];', 'tools = false;', 'invalid synthetic profile'),
            (INPUT, 'common.agent.max_turns = 1;', 'common = [ ];', 'invalid synthetic profile'),
            (SOUL, 'synthetic-v1', 'wrong', 'invalid synthetic profile'),
            (INPUT, 'synthetic-v1', 'wrong', 'invalid synthetic source'),
            (INPUT, 'outputs =', 'inputs = {}; outputs =', 'invalid synthetic source'),
            (INPUT, 'fixtureId =', '__toString = _: toString ./.; fixtureId =', 'invalid synthetic source'),
            (INPUT, '"synthetic-v1"', 'builtins.readFile ../canary', f"opening '{canary}': Permission denied"),
            (INPUT, '"isouser"', '"otheruser"', 'invalid synthetic metadata'),
            (INPUT, 'rootHashedPassword = "!";', '', 'invalid synthetic metadata'),
            (INPUT, '192.0.2.10', '127.0.0.1', 'invalid synthetic network'),
            (INPUT, 'agent.example.invalid', 'localhost', 'invalid synthetic network'),
            (INPUT, 'homebox.example.invalid', 'localhost', 'invalid synthetic network'),
            (SOPS, SOPS.read_text(), '{}', 'invalid synthetic SOPS'),
        ):
            original = path.read_bytes()
            require(original.count(old.encode()) == 1, f'stale mutation: {old}')
            changed = original.replace(old.encode(), new.encode())
            target = root / path
            target.write_bytes(changed)
            require(target.read_bytes() == changed, 'mutation failed')
            require(rejection(root) == expected, 'schema rejection')
            target.write_bytes(original)
            require(target.read_bytes() == original, 'restore failed')
        source = root / INPUT
        moved = source.rename(root / 'source')
        require(INPUT.name not in os.listdir(source.parent) and moved.read_bytes() == INPUT.read_bytes(),
                'rename failed')
        try:
            evaluate(root, PROBE)
        except FileNotFoundError as error:
            require(error.filename == str(source), 'wrong missing file')
        else:
            raise Failure('accepted missing input')
        source.symlink_to(moved)
        require(source.readlink() == moved, 'link failed')
        try:
            evaluate(root, PROBE)
        except Failure as error:
            require(str(error) == f'expected a regular file: {source!r}', 'wrong symlink failure')
        else:
            raise Failure('accepted indirect input')
    return marker


if __name__ == '__main__':
    os.umask(0o077)
    require(len(sys.argv) == 1 and sys.flags.isolated and sys.executable.startswith('/nix/store/'),
            'use ./tools/run python3 -I -B tools/test_synthetic.py')
    try:
        require(suite() == MARKER, 'incomplete schema test')
    except Failure as error:
        sys.exit(SCHEMA_ERRORS.get((str(error) + '\n').encode(), 'unknown'))
    except (OSError, ValueError):
        sys.exit('unknown')
    emit(MARKER)
