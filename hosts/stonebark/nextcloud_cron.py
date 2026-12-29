"""Nextcloud CLI jobs for the Stonebark system timer."""

import fcntl
import json
import os
import re
import select
import subprocess
import sys
import time
from pathlib import Path

ROOT = '/var/lib/nextcloud'
INFLIGHT = Path('/run/stonebark-nextcloud-cron.inflight')
PROBE_LIMIT = 16 * 1024
PROBE_TIMEOUT = 30
WRITER_TIMEOUT = 600


def run(command, output=subprocess.PIPE):
    timeout = PROBE_TIMEOUT if output == subprocess.PIPE else WRITER_TIMEOUT
    deadline = time.monotonic() + timeout
    data = bytearray()
    # Unbuffered reads: never collect an unbounded response from the app.
    with subprocess.Popen(command, stdout=output, stderr=subprocess.DEVNULL, bufsize=0) as proc:
        try:
            while proc.stdout is not None:
                left = deadline - time.monotonic()
                if left <= 0 or not select.select([proc.stdout], [], [], left)[0]:
                    raise subprocess.TimeoutExpired(command, timeout)
                chunk = proc.stdout.read(PROBE_LIMIT + 1 - len(data))
                if not chunk:
                    break
                data.extend(chunk)
                if len(data) > PROBE_LIMIT:
                    raise ValueError
            if proc.wait(timeout=deadline - time.monotonic()):
                raise subprocess.CalledProcessError(proc.returncode, command)
            return data
        finally:
            if proc.returncode is None:
                proc.kill()  # Popen's context manager reaps the client.


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def reject_constant(_):
    raise ValueError


def tick():
    state = run(['systemctl', 'show', '-p', 'ActiveState', '--value', 'podman-nextcloud.service']).strip()
    if state in (b'inactive', b'activating', b'deactivating'):
        print('Skipping: Nextcloud stopped or transitioning')
        return
    if state != b'active':
        raise ValueError
    info = run(['podman', 'container', 'inspect', '--format', '{{.ID}} {{.State.Running}}', 'nextcloud'])
    match = re.fullmatch(rb'([0-9a-f]{64}) (true|false)\n?', info)
    if not match:
        raise ValueError
    if match[2] == b'false':
        print('Skipping: Nextcloud container stopped')
        return
    php = ['podman', 'exec', '--user', 'www-data', '--workdir', '/var/www/html',
           match[1].decode('ascii'), 'php', '-d', 'apc.enable_cli=1']
    # Either PHP process can outlive its Podman client. Keep one marker across both.
    fd = os.open(INFLIGHT, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        body = run([*php, 'occ', 'status', '--output=json'])
        try:
            ready = status_ready(body)
        except (ValueError, RecursionError):
            # Status exited successfully; only its response was invalid.
            clear_marker(fd)
            raise
        if ready:
            check_marker(fd)
            run([*php, '-f', '/var/www/html/cron.php'], subprocess.DEVNULL)
        clear_marker(fd)
        if not ready:
            print('Skipping: Nextcloud maintenance or database upgrade required')
    finally:
        os.close(fd)


def check_marker(fd):
    if not os.path.samestat(os.fstat(fd), INFLIGHT.lstat()):
        raise FileExistsError(INFLIGHT)


def clear_marker(fd):
    check_marker(fd)
    INFLIGHT.unlink()


def status_ready(body):
    status = json.loads(body, object_pairs_hook=unique, parse_constant=reject_constant)
    if (not isinstance(status, dict) or status.get('installed') is not True
            or not isinstance(status.get('maintenance'), bool)
            or not isinstance(status.get('needsDbUpgrade'), bool)):
        raise ValueError
    return not (status['maintenance'] or status['needsDbUpgrade'])


def locked_tick():
    # Restic preparation takes the same lock before stopping any writer.
    fd = os.open(ROOT, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('Skipping: Nextcloud busy')
            return
        try:
            INFLIGHT.lstat()
        except FileNotFoundError:
            pass
        else:
            raise FileExistsError(INFLIGHT)
        tick()
    finally:
        os.close(fd)


def main():
    try:
        locked_tick()
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError) as error:
        print(f'Nextcloud background jobs failed: {type(error).__name__}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
