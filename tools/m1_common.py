"""Checked subprocess and path boundaries for a stable, trusted checkout."""
from contextlib import contextmanager
import os
from pathlib import Path
import signal
import stat
import subprocess as sp


class Failure(Exception):
    def __init__(self, message, *, reason='invalid', trace='-'):
        super().__init__(message)
        self.reason, self.trace = reason, trace
        self.operation = self.target = '-'


def status(result):
    if result.returncode:
        return 'signal' if result.returncode < 0 else 'exit'
    return 'stderr' if result.stderr else 'invalid'


class ProcessCloseFailure(Failure):
    """Keep the completed result available for command-specific validation."""
    def __init__(self, result, close_error):
        reason = status(result) if result.returncode or result.stderr else 'io'
        super().__init__('command failed', reason=reason)
        self.result, self.close_error = result, close_error


def require(condition, message):
    if not condition:
        raise Failure(message)


def store_location(path):
    # Hermes sweeps each profile's cache/scratch independently of the suite.
    require(not any(p.name == 'scratch' and p.parent.name == 'cache'
                    for p in (path, *path.parents)), 'use a private unswept fixture directory')


def emit(data, fd=1):
    if isinstance(data, str):
        data = data.encode()
    while data:
        n = os.write(fd, data)
        require(n > 0, 'short write')
        data = data[n:]


@contextmanager
def preserve(resource):
    """For non-suppressing managers: close errors fail success, not replace failure."""
    primary = None
    try:
        with resource as value:
            try:
                yield value
            except Exception as error:
                primary = error
                raise
    except Exception:
        if primary is not None:
            raise primary from None
        raise


def run_process(*cmd, env=None, timeout=120, pass_fds=()):
    try:
        proc = sp.Popen(cmd, env=env, stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.PIPE,
                        start_new_session=True, pass_fds=pass_fds)
    except OSError as error:
        raise Failure('command launch failed', reason='launch') from error
    result = None
    try:
        with preserve(proc):
            try:
                out, err = proc.communicate(timeout=timeout)
            except BaseException as exc:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                if isinstance(exc, sp.TimeoutExpired):
                    raise Failure('command timed out', reason='timeout') from exc
                raise
            result = sp.CompletedProcess(cmd, proc.returncode, out, err)
    except OSError as error:
        if result is not None:
            raise ProcessCloseFailure(result, error) from error
        raise
    return result


@contextmanager
def validating_result(run, *args, **kwargs):
    """Validate one completed command before reporting a secondary close error."""
    try:
        result = run(*args, **kwargs)
    except ProcessCloseFailure as error:
        yield error.result
        raise error.close_error from None
    else:
        yield result


@contextmanager
def validating_output(read, *args, **kwargs):
    """For capture/child: only clean status permits stdout validation, never further work."""
    try:
        output = read(*args, **kwargs)
    except ProcessCloseFailure as error:
        if error.result.returncode or error.result.stderr:
            raise
        yield error.result.stdout
        raise  # Keep any operation already assigned by the child boundary.
    else:
        yield output


def capture(*cmd, env=None):
    result = run_process(*cmd, env=env)
    if result.returncode or result.stderr:
        if os.environ.get('M1_CHILD') == '1':
            raise Failure('command failed', reason=status(result))
        emit(result.stderr, 2)
        if cmd[0] not in ('git', 'nix-instantiate'):
            emit(result.stdout, 2)
        reason = f'exit {result.returncode}' if result.returncode else 'unexpected stderr'
        raise Failure(f'{cmd!r}: {reason}')
    return result.stdout


def tracked():
    with validating_output(capture, 'git', 'ls-files', '-z') as first:
        require(first.endswith(b'\0'), 'inconsistent or empty tracked path list')
        paths = [os.fsdecode(p) for p in first[:-1].split(b'\0')]
        for p in paths:
            require(p not in ('', '.') and not p.startswith('/') and '..' not in Path(p).parts
                    and str(Path(p)) == p, 'invalid tracked path')
    with validating_output(capture, 'git', 'ls-files', '--cached', '-z') as other:
        require(first == other, 'inconsistent or empty tracked path list')
    return paths


def regular(path):
    # lstat every component without following a symlinked parent.
    file = Path(path)
    for parent in reversed(file.parents):
        require(stat.S_ISDIR(os.lstat(parent).st_mode), f'expected a directory: {parent!r}')
    require(stat.S_ISREG(os.lstat(file).st_mode), f'expected a regular file: {path!r}')
