"""Private hooks for the Stonebark systemd Restic unit. Never run by hand."""

import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path


MOUNT = Path('/srv/storage')
REPO = MOUNT / 'backups/stonebark'
RECEIPT = REPO.with_suffix('.receipt')
STATE = Path('/var/lib/stonebark-backup')
STAGE = STATE / 'capture'
RUNTIME = Path('/run/restic-backups-stonebark')
INFLIGHT = Path('/run/stonebark-nextcloud-cron.inflight')
SOURCES = {
    'actualbudget': ('podman-actualBudget.service', Path('/var/lib/actualbudget')),
    'homebox': ('podman-homebox.service', Path('/var/lib/homebox')),
    'nextcloud': ('podman-nextcloud.service', Path('/var/lib/nextcloud/html')),
    'hermes': ('hermes-agent.service', Path('/var/lib/hermes')),
}


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def run(*args, output=subprocess.PIPE):
    # Leave time for plaintext removal within ExecStopPost's 10-minute limit.
    result = subprocess.run(args, check=True, stdout=output, stderr=subprocess.DEVNULL,
                            timeout=60 if args[0] == 'systemctl' else None)
    if output == subprocess.PIPE:
        return result.stdout.decode().strip()


def disk(path):
    # systemd's private bind may repeat a mount; reject competing devices.
    dev, = set(run('findmnt', '-ernv', '-T', path, '-o', 'SOURCE').splitlines())
    devices = run('lsblk', '-srnpo', 'NAME,TYPE', dev).splitlines()
    drives = [row.split()[0] for row in devices if row.endswith(' disk')]
    require(len(drives) == 1, 'expected a direct single-disk filesystem')
    return drives[0]


def destination():
    uuid, repo_id = Path('/run/secrets/restic_identity').read_text().splitlines()
    mounts = run('findmnt', '-rnT', MOUNT, '-o', 'TARGET,FSTYPE,UUID').splitlines()
    require(uuid and set(mounts) == {f'{MOUNT} btrfs {uuid}'}, 'wrong backup mount')
    require(len(list((Path('/sys/fs/btrfs') / uuid / 'devices').iterdir())) == 1,
            'expected a single-device destination')
    drive = disk(MOUNT)
    require(drive not in {disk('/'), disk(STATE)}, 'backup disk is not independent')
    for path in (MOUNT, REPO.parent, REPO, STATE):
        st = path.stat()
        require(path.resolve() == path and path.is_dir() and st.st_uid == 0 and not st.st_mode & 0o022,
                'untrusted directory')
        if path != MOUNT:
            require(not st.st_mode & 0o077, 'directory must be private')
    require(REPO.stat().st_dev == MOUNT.stat().st_dev == REPO.parent.stat().st_dev,
            'repository crossed a filesystem boundary')
    require(not os.statvfs(REPO).f_flag & os.ST_RDONLY, 'read-only repository')
    for path in (STATE, MOUNT):
        usage = shutil.disk_usage(path)
        print(f'{path}: {usage.free} bytes free', flush=True)
        require(usage.free > usage.total // 10, 'less than 10% reserve')
    return drive, repo_id


def authenticate(repo_id):
    require(os.environ['RESTIC_REPOSITORY'] == str(REPO), 'unexpected repository path')
    require(json.loads(run('restic', '--no-cache', '--no-lock', 'cat', 'config'))['id'] == repo_id,
            'unexpected repository ID')


def preflight():
    drive, repo_id = destination()
    run('smartctl', '-H', drive)
    run('btrfs', 'device', 'stats', '-c', MOUNT)
    authenticate(repo_id)
    mounts = run('findmnt', '-rno', 'TARGET').splitlines()
    stage_fs = run('findmnt', '-rnT', STATE, '-o', 'FSTYPE,UUID')
    require(stage_fs.startswith('btrfs '), 'staging requires Btrfs')
    for unit, src in SOURCES.values():
        require(src.resolve() == src and src.is_dir() and any(src.iterdir()), 'missing source')
        require(run('findmnt', '-rnT', src, '-o', 'FSTYPE,UUID') == stage_fs
                and not any(m.startswith(f'{src}/') for m in mounts),
                'unexpected source mount')
        require(active(unit) == 'active', 'expected all writers running before capture')


def active(unit):
    return run('systemctl', 'show', '-p', 'ActiveState', '--value', unit)


def resume(unit, marker):
    run('systemctl', 'start', unit)
    require(active(unit) == 'active', 'failed to resume writer')
    marker.unlink()


def dump_database():
    for name, command in [('globals.sql', 'pg_dumpall --globals-only'),
                          ('nextcloud.dump', 'pg_dump --format=custom --dbname=nextcloud')]:
        with (STAGE / name).open('xb') as f:
            run('podman', 'exec', 'nextcloud-db', 'sh', '-ec',
                'export PGUSER="${POSTGRES_USER:-postgres}"; exec ' + command, output=f)
            require(f.tell() > 0, 'empty database export')


def prepare():
    (STATE / 'pending').touch()
    # Drain nextcloud-cron within the prepare timeout, before any downtime.
    fd = os.open(SOURCES['nextcloud'][1].parent, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            INFLIGHT.lstat()
        except FileNotFoundError:
            pass
        else:
            raise RuntimeError('Nextcloud cron completion unconfirmed')
        capture()
    finally:
        os.close(fd)


def capture():
    preflight()
    STAGE.mkdir(mode=0o700)
    (RUNTIME / 'owned').touch(exist_ok=False)
    for name, (unit, src) in SOURCES.items():
        marker = RUNTIME / name
        require(active(unit) == 'active', 'writer state changed')
        marker.touch(exist_ok=False)
        try:
            run('systemctl', 'stop', unit)
            require(active(unit) == 'inactive', 'writer not stopped')
            require(src.resolve() == src and src.is_dir() and any(src.iterdir()), 'source unavailable')
            if name == 'nextcloud':
                dump_database()
            run('cp', '--archive', '--reflink=always', '--', src, STAGE / name)
            require(active(unit) == 'inactive', 'writer restarted during capture')
        finally:
            resume(unit, marker)
    # Revalidate after downtime, before handing off to the native backup.
    authenticate(destination()[1])


def verify():
    # Only reached on exit 0. Restic can save a snapshot even on exit 3.
    _, repo_id = destination()
    authenticate(repo_id)
    records = json.loads(run('restic', 'snapshots', '--json', '--tag', os.environ['INVOCATION_ID']))
    require(len(records) == 1 and records[0]['paths'] == [str(STAGE)], 'unexpected snapshot')
    checked, full = STATE / 'checked', STATE / 'read-all'

    def due(path, days):
        return (not path.exists() or path.read_text() != repo_id
                or not 0 <= time.time() - path.stat().st_mtime < days * 86400)

    if due(full, 30):
        run('restic', 'check', '--read-data', output=subprocess.DEVNULL)
        full.write_text(repo_id)
        checked.write_text(repo_id)
    elif due(checked, 7):
        run('restic', 'check', output=subprocess.DEVNULL)
        checked.write_text(repo_id)
    (RUNTIME / 'complete').write_text(records[0]['id'])


def cleanup():
    # ExecStopPost also runs when preparation is interrupted or fails.
    try:
        for name, (unit, _) in SOURCES.items():
            marker = RUNTIME / name
            if marker.exists():
                resume(unit, marker)
    finally:
        if (RUNTIME / 'owned').exists():
            shutil.rmtree(STAGE)
    complete = RUNTIME / 'complete'
    if os.environ['SERVICE_RESULT'] == 'success' and complete.exists():
        authenticate(destination()[1])
        pending = STATE / 'pending'
        # A receipt on the source disk alone would be lost with that disk.
        tmp = RECEIPT.with_suffix('.' + os.environ['INVOCATION_ID'])
        with tmp.open('x') as out:
            out.write(f'{complete.read_text()} {int(pending.stat().st_mtime)}\n')
            out.flush()
            os.fsync(out.fileno())
        tmp.replace(RECEIPT)
        pending.unlink()


def status():
    _, repo_id = destination()
    require(not (STATE / 'pending').exists(), 'run incomplete or in progress')
    snapshot, started = RECEIPT.read_text().split()
    require(re.fullmatch('[a-f0-9]{64}', snapshot), 'invalid receipt')
    age = time.time() - int(started)
    print(f'Last complete set: {snapshot}, age {age / 3600:.1f}h')
    for stamp in ('checked', 'read-all'):
        path = STATE / stamp
        require(path.read_text() == repo_id, 'repository identity changed')
        stamp_age = time.time() - path.stat().st_mtime
        require(stamp_age >= 0, f'future integrity-check timestamp: {stamp}')
        print(f'{stamp}: {stamp_age / 86400:.1f} days ago')
    require(0 <= age < 30 * 3600, 'stale or future receipt')


if __name__ == '__main__':
    try:
        require(os.geteuid() == 0, 'operator access required')
        if sys.argv[1] == 'status':
            status()
        else:
            require(os.environ.get('INVOCATION_ID'), 'system service only')
            {'prepare': prepare, 'verify': verify, 'cleanup': cleanup}[sys.argv[1]]()
    except subprocess.TimeoutExpired as error:
        sys.exit(f'stonebark backup {sys.argv[1]} failed: {error.cmd[0]} timed out')
    except subprocess.CalledProcessError as error:
        sys.exit(f'stonebark backup {sys.argv[1]} failed: {error.cmd[0]} exited {error.returncode}')
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(f'stonebark backup {sys.argv[1]} failed: {error if isinstance(error, RuntimeError) else type(error).__name__}')
