"""Static M1 gate. Never execute the inspected files."""
import os
import re

from m1_common import Failure, capture, emit, regular, require, run_process, tracked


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


def check_workflow():
    path = '.github/workflows/check.yml'
    paths = tracked()
    require(paths.count(path) == 1, 'expected one tracked workflow: ' + path)
    regular(path)
    require(os.lstat(path).st_nlink == 1, 'multiple links: ' + path)
    # actionlint also looks for project configuration. Never follow links
    # or let an untracked local file silently change the rules.
    entries = os.listdir('.github')
    for name in ('actionlint.yaml', 'actionlint.yml'):
        config = '.github/' + name
        try:
            info = os.lstat(config)
        except FileNotFoundError:
            require(name not in entries and config not in paths, 'missing config: ' + config)
            continue
        regular(config)
        require(info.st_nlink == 1, 'multiple links: ' + config)
        require(paths.count(config) == 1, 'expected tracked config: ' + config)

    # The pinned actionlint is a shell wrapper. Require the complete binary
    # report, including both zero counts and no disabled rules or diagnostics.
    result = run_process('actionlint', '-verbose', path)
    file = re.escape(os.fsencode(path))
    report = (rb'verbose: Linting ' + file + rb'\n'
              rb'verbose: Using project at ' + re.escape(os.getcwdb()) + rb'\n'
              rb'verbose: Found 0 parse errors in [0-9]+ ms for ' + file + rb'\n'
              rb'verbose: Found total 0 errors in [0-9]+ ms for ' + file + rb'\n')
    if result.returncode or result.stdout or not re.fullmatch(report, result.stderr):
        emit(result.stdout + result.stderr, 2)
        raise Failure(f'failed or incomplete actionlint check (exit {result.returncode})')
    return 'workflow'


def check(mode):
    os.environ.update(LC_ALL='C', GIT_NO_LAZY_FETCH='1')
    if mode == 'workflow':
        return check_workflow()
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
