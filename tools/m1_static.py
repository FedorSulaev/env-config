"""Static M1 gate. Never execute the inspected files."""
import os
import re

from m1_common import capture, emit, regular, require, tracked


COMMANDS = {
    'parse': [('nix-instantiate', '--parse')],
    'fmt-check': [('nixfmt', '--check')],
    'lint': [('statix', 'check', '--unrestricted', '--format', 'errfmt'),
             ('deadnix', '--fail', '--hidden')],
}


def dialect(path):
    # A short read must not turn a script into an ignored extensionless file.
    regular(path)
    before = os.lstat(path)
    with open(path, 'rb', opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW)) as stream:
        data = stream.read()
        after = os.fstat(stream.fileno())
    require(os.path.samestat(before, after) and len(data) == before.st_size == after.st_size,
            f'incomplete read: {path!r}')

    if data.startswith(b'#!'):
        words = iter(re.findall(rb'[^ \t]+', data.partition(b'\n')[0][2:]))

        def interpreter(word, kind):
            name = os.path.basename(word)
            require(re.fullmatch(rb'[A-Za-z0-9_./:+,@%][A-Za-z0-9_./:+,@%-]*', word)
                    and name not in (b'', b'.', b'..'), f'unsupported {kind} shebang: {path!r}')
            return name

        name = interpreter(next(words, b''), 'direct')
        if name == b'env':
            word = next(words, b'')
            for flag in (b'-S', b'--'):
                if word == flag:
                    word = next(words, b'')
            while re.fullmatch(rb'[A-Za-z_][A-Za-z0-9_]*=[A-Za-z0-9_./:+,@%=-]*', word):
                word = next(words, b'')
            name = interpreter(word, 'env')
        if name in (b'bash', b'sh'):
            return name.decode()
    return 'bash' if path.endswith(('.sh', '.bash')) else None


def check_shell():
    files = [p for p in tracked() if os.path.splitext(p)[1] in ('', '.sh', '.bash')]
    require(len(files) == len(set(files)), 'duplicate tracked shell path')
    # Do not inherit shell startup files, exported functions or ShellCheck options.
    env = {'PATH': os.environ['PATH'], 'LC_ALL': 'C'}
    count = 0
    for path in files:
        shell = dialect(path)
        if not shell:
            continue
        for cmd in ((shell, '-n'), ('shellcheck', '--norc', '-s', shell, '-f', 'gcc')):
            out = capture(*cmd, './' + path, env=env)
            emit(out, 2)
            require(not out, f'unexpected output from {cmd[0]} on {path!r}')
        count += 1
    require(count, 'no tracked shell files')
    emit(f'shell-check: {count} files checked\n')
    return 'shell-check'


def check(mode):
    os.environ.update(LC_ALL='C', GIT_NO_LAZY_FETCH='1')
    if mode == 'shell-check':
        return check_shell()
    require(mode in COMMANDS, f'unknown check: {mode}')
    files = [p for p in tracked() if p.endswith('.nix')]
    require(files, 'no tracked Nix files')
    require(len(files) == len(set(files)), 'duplicate tracked Nix path')
    for path in files:
        regular(path)
        if mode == 'lint':
            require(os.path.basename(path) != '.nix',
                    f'statix skips files named .nix; rename {path!r}')
        for cmd in COMMANDS[mode]:
            out = capture(*cmd, './' + path)
            # Only the parser produces stdout on success (the parsed expression).
            if mode == 'parse':
                require(out.strip(), f'no parser output for {path!r}')
            else:
                emit(out, 2)
                require(not out, f'unexpected output from {cmd[0]} on {path!r}')
    emit(f'{mode}: {len(files)} files checked\n')
    return mode
