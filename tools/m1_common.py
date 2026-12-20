"""Checked subprocess and path boundaries for a stable, trusted checkout."""
import os
from pathlib import Path
import signal
import stat
import subprocess as sp


class Failure(Exception):
    pass


def require(condition, message):
    if not condition:
        raise Failure(message)


def emit(data, fd=1):
    if isinstance(data, str):
        data = data.encode()
    while data:
        n = os.write(fd, data)
        require(n > 0, 'short write')
        data = data[n:]


def run_process(*cmd, env=None, timeout=120, pass_fds=()):
    with sp.Popen(cmd, env=env, stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.PIPE,
                  start_new_session=True, pass_fds=pass_fds) as proc:
        try:
            out, err = proc.communicate(timeout=timeout)
        except BaseException as exc:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            if isinstance(exc, sp.TimeoutExpired):
                raise Failure(f'timed out: {cmd[0]}') from exc
            raise
        return sp.CompletedProcess(cmd, proc.returncode, out, err)


def capture(*cmd, env=None):
    result = run_process(*cmd, env=env)
    emit(result.stderr, 2)
    if result.returncode or result.stderr:
        if cmd[0] not in ('git', 'nix-instantiate'):
            emit(result.stdout, 2)
        reason = f'exit {result.returncode}' if result.returncode else 'unexpected stderr'
        raise Failure(f'{cmd!r}: {reason}')
    return result.stdout


def tracked():
    first = capture('git', 'ls-files', '-z')
    other = capture('git', 'ls-files', '--cached', '-z')
    require(first == other and first.endswith(b'\0'), 'inconsistent or empty tracked path list')
    paths = [os.fsdecode(p) for p in first[:-1].split(b'\0')]
    for p in paths:
        require(p not in ('', '.') and not p.startswith('/') and '..' not in Path(p).parts
                and str(Path(p)) == p, 'invalid tracked path')
    return paths


def regular(path):
    # lstat every component without following a symlinked parent.
    file = Path(path)
    for parent in reversed(file.parents):
        require(stat.S_ISDIR(os.lstat(parent).st_mode), f'expected a directory: {parent!r}')
    require(stat.S_ISREG(os.lstat(file).st_mode), f'expected a regular file: {path!r}')
