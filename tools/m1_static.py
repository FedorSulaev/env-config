"""Static M1 gate. Never execute the inspected files."""
import os

from m1_common import capture, emit, regular, require, tracked


COMMANDS = {
    'parse': [('nix-instantiate', '--parse')],
    'fmt-check': [('nixfmt', '--check')],
    'lint': [('statix', 'check', '--unrestricted', '--format', 'errfmt'),
             ('deadnix', '--fail', '--hidden')],
}


def check(mode):
    os.environ.update(LC_ALL='C', GIT_NO_LAZY_FETCH='1')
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
