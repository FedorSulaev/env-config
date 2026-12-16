"""Checked, byte-oriented boundaries for M1. Assumes stable private parents."""
import json
import os
from pathlib import Path
import signal
import stat
import subprocess as sp


class Failure(Exception):
    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code if 0 < code < 256 else 1


def require(condition, message, code=1):
    if not condition:
        raise Failure(message, code)


def emit(data, fd=1):
    if isinstance(data, str):
        data = data.encode()
    while data:
        n = os.write(fd, data)
        require(n > 0, 'short write')
        data = data[n:]


def capture(*cmd, timeout=120, env=None, cwd=None, pass_fds=(), stdin=sp.DEVNULL):
    # Pipes belong to this launch only. No shell, no text decoding, no reuse
    # of partial bytes on timeout or on failure to launch/read/wait.
    with sp.Popen(cmd, stdin=stdin, stdout=sp.PIPE, stderr=sp.PIPE, cwd=cwd,
                  env=env, pass_fds=pass_fds, start_new_session=True) as proc:
        try:
            out, err = proc.communicate(timeout=timeout)
        except BaseException as exc:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            if isinstance(exc, sp.TimeoutExpired):
                raise Failure(f'timed out: {cmd[0]}', 124) from exc
            raise
        require(proc.returncode >= 0, f'signal {-proc.returncode}: {cmd[0]}')
        return sp.CompletedProcess(cmd, proc.returncode, out, err)


def checked(*cmd, **kw):
    result = capture(*cmd, **kw)
    emit(result.stderr, 2)
    require(result.returncode == 0, f'{cmd[0]} failed (exit {result.returncode})', result.returncode)
    return result.stdout


def one_json(data):
    def unique(items):
        obj = dict(items)
        require(len(obj) == len(items), 'duplicate JSON key')
        return obj
    return json.loads(data.decode('utf-8'), object_pairs_hook=unique,
                      parse_constant=lambda _: require(False, 'invalid JSON constant'))


def direct(path, directory=False, optional=False):
    # Do not use Path.is_* or exists(): they also swallow EIO and EACCES.
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        if optional:
            return None
        raise
    if not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode):
        raise Failure(f'indirect or invalid path: {path}', 2)
    return info


def regular(path, prefix='missing or indirect fixture file', code=1, dot=False):
    for component in [*reversed(Path(path).parents), Path(path)]:
        if component == Path('.'):
            continue
        parent = component != Path(path)
        try:
            direct(component, parent)
        except (FileNotFoundError, Failure):
            display = './' + str(component) if parent and dot else str(component)
            raise Failure(f'{prefix}: {display}', code) from None


def tracked(*roots):
    args = ['--', *roots] if roots else []
    first = checked('git', 'ls-files', '-z', *args)
    other = checked('git', 'ls-files', '--cached', '-z', *args)
    require(first == other and first.endswith(b'\0'), 'inconsistent tracked path list', 2)
    paths = [os.fsdecode(p) for p in first[:-1].split(b'\0')]
    for p in paths:
        require(p not in ('', '.') and not p.startswith('/') and '..' not in Path(p).parts
                and str(Path(p)) == p and (not roots or p.split('/')[0] in roots), 'invalid tracked path', 2)
    return paths
