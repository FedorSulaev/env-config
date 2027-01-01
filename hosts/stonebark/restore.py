"""Owner-operated Stonebark recovery. Never invoked by a service or timer."""
import argparse
import ctypes
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

MOUNT = Path('/srv/storage')
REPO = MOUNT / 'backups/stonebark'
STATE = Path('/var/lib/stonebark-backup')
CAPTURE = STATE / 'capture'
ROOT = Path('/var/lib/nextcloud')
PENDING = ROOT / '.restore-pending'
PROBE = Path('/run/stonebark-restore-testing')
WEB = 'podman-nextcloud.service'
DB = 'podman-nextcloud-db.service'
CACHE = 'podman-nextcloud-redis.service'
BACKUP = 'restic-backups-stonebark.service'
CRON = 'nextcloud-cron.service'
FULL = r'[0-9a-f]{64}'


class ReceiptError(RuntimeError):
    pass


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def parse(argv):
    parser = argparse.ArgumentParser(prog='stonebark-restore', allow_abbrev=False)
    actions = parser.add_subparsers(dest='command', required=True)
    actions.add_parser('list', help='show full snapshot IDs; not proof of completeness')
    actions.add_parser('verify', help='check the entire repository including data')
    app = actions.add_parser('nextcloud', allow_abbrev=False)
    app.add_argument('--snapshot', required=True, help='independently recorded full snapshot ID')
    app.add_argument('--receipt', type=Path, default=REPO.with_suffix('.receipt'),
                     help='matching private receipt (default: last completed run)')
    modes = app.add_mutually_exclusive_group(required=True)
    modes.add_argument('--dry-run', action='store_true', help='inspect the restore plan without writes')
    modes.add_argument('--target', type=Path, help='extract into a new absolute directory only')
    modes.add_argument('--apply', action='store_true', help='offline console only: replace Nextcloud')
    args = parser.parse_args(argv)
    if args.command == 'nextcloud' and not re.fullmatch(FULL, args.snapshot):
        parser.error('expected a full lowercase snapshot ID, not latest or a prefix')
    return args


def select(record, snapshot, receipt):
    require(re.fullmatch(FULL, snapshot) and record['id'] == snapshot
            and record['paths'] == [str(CAPTURE)], 'wrong snapshot or capture path')
    tags = record.get('tags')
    require(isinstance(tags, list) and len(tags) == 1 and re.fullmatch('[a-f0-9]{32}', tags[0]),
            'invalid systemd invocation tag')
    if not re.fullmatch(snapshot.encode() + rb' [0-9]+\n', receipt):
        raise ReceiptError('receipt does not match the selected snapshot')


def run(*cmd, stdin=None, quiet=False, timeout=3600):
    return subprocess.run(cmd, check=True, timeout=timeout, stdin=stdin or subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL if quiet else subprocess.PIPE,
                          stderr=subprocess.DEVNULL).stdout


def trusted(path, private=False):
    info = path.stat()
    require(path.is_dir() and path.resolve(strict=True) == path and info.st_uid == os.geteuid()
            and not info.st_mode & (0o077 if private else 0o022), 'unsafe directory')


def check_target(path):
    require(path.is_absolute() and not os.path.lexists(path)
            and not any(path.is_relative_to(p) for p in (ROOT, MOUNT, REPO, CAPTURE)),
            'refusing existing or reserved destination')
    trusted(path.parent, private=True)


def space(path, needed):
    usage = shutil.disk_usage(path)
    require(0 < needed < usage.free - usage.total // 10, 'insufficient free space including reserve')


def repository():
    uuid, identity = Path('/run/secrets/restic_identity').read_text().splitlines()
    mount = run('findmnt', '-rnT', MOUNT, '-o', 'TARGET,FSTYPE,UUID').decode().strip()
    require(uuid and mount == f'{MOUNT} btrfs {uuid}' and re.fullmatch(FULL, identity),
            'unexpected backup filesystem or identity')
    trusted(MOUNT)
    for path in (REPO.parent, REPO):
        trusted(path, private=True)
        require(path.stat().st_dev == MOUNT.stat().st_dev, 'unexpected repository mount')
    cmd = ['restic', '--no-cache', '--no-lock', '-r', REPO, '-p', '/run/secrets/restic_password']
    require(json.loads(run(*cmd, 'cat', 'config'))['id'] == identity, 'wrong repository')
    return cmd


def plan(cmd, snapshot, receipt):
    record, = json.loads(run(*cmd, 'snapshots', '--json', snapshot))
    select(record, snapshot, receipt)
    # Conservative: reserve for the entire snapshot even though we restore only two paths.
    size = json.loads(run(*cmd, 'stats', '--json', snapshot))['total_size']
    require(type(size) is int and size > 0, 'invalid snapshot size')
    return size


def extract(cmd, snapshot, target, dry=False):
    run(*cmd, 'restore', snapshot, '--target', target, '--dry-run' if dry else '--verify',
        '--include', CAPTURE / 'nextcloud', '--include', CAPTURE / 'nextcloud.dump', quiet=True)
    if dry:
        return
    source = target / CAPTURE.relative_to('/')
    html, dump = source / 'nextcloud', source / 'nextcloud.dump'
    require(source.resolve(strict=True) == source and set(source.iterdir()) == {html, dump},
            'unexpected restore layout')
    for file in (dump, html / 'config/config.php', html / 'version.php', html / 'occ', html / 'data/.ncdata'):
        require(file.resolve(strict=True) == file and file.is_file() and file.stat().st_size,
                'missing or unsafe Nextcloud content')
    with dump.open('rb') as stream:
        require(stream.read(5) == b'PGDMP', 'expected a custom PostgreSQL dump')
    return html, dump


def state(unit):
    return run('systemctl', 'show', '-p', 'ActiveState', '--value', unit, timeout=30).strip()


def service(action, unit):
    print(action, unit, flush=True)
    run('systemctl', action, unit, timeout=180)
    require(state(unit) == (b'active' if action == 'start' else b'inactive'), 'unit state mismatch')


def offline():
    require(state('nginx.service') == b'inactive', 'isolate clients and stop nginx separately first')
    require(not os.path.lexists('/run/stonebark-nextcloud-cron.inflight'), 'unresolved cron operation')
    require(state(CRON) == b'inactive' and state(BACKUP) == b'inactive', 'backup or cron not idle')
    require(state('nextcloud-office.service') in (b'inactive', b'active'), 'Office not settled')


def stopped():
    running = run('podman', 'ps', '--format', '{{.Names}}').decode().splitlines()
    require(not {'nextcloud', 'nextcloud-db', 'nextcloud-redis'}.intersection(running),
            'container still running')


def ready(*cmd):
    for _ in range(60):
        try:
            return run(*cmd, timeout=10)
        except subprocess.CalledProcessError:
            time.sleep(1)
    raise RuntimeError('readiness timeout')


def import_database(dump):
    # The temporary server in the postgres entrypoint listens on a Unix socket only.
    ready('podman', 'exec', 'nextcloud-db', 'pg_isready', '-h', '127.0.0.1', '-d', 'nextcloud')
    require((ROOT / 'postgres/PG_VERSION').is_file(), 'new database not on the expected volume')
    db = ['podman', 'exec', '-i', 'nextcloud-db', 'sh', '-ec',
          'export PGUSER="${POSTGRES_USER:-postgres}"; exec "$@"', 'restore']
    with dump.open('rb') as stream:
        run(*db, 'pg_restore', '--exit-on-error', '--single-transaction', '--no-owner',
            '--no-privileges', '-d', 'nextcloud', stdin=stream, quiet=True)
    require(run(*db, 'psql', '-XAt', '-d', 'nextcloud', '-c',
                'SELECT EXISTS (SELECT 1 FROM oc_filecache)').strip() == b't', 'empty file catalog')


def check_web():
    occ = ['podman', 'exec', '--user', 'www-data', '--workdir', '/var/www/html', 'nextcloud',
           'php', '-d', 'apc.enable_cli=1', 'occ']
    require(ready('podman', 'exec', 'nextcloud-redis', 'redis-cli', 'ping').strip() == b'PONG',
            'Redis unavailable')
    info = json.loads(ready(*occ, 'status', '--output=json'))
    require(info['installed'] is True and info['maintenance'] is False
            and info['needsDbUpgrade'] is False and info['versionstring'] == '35.0.4',
            'Nextcloud not ready or incompatible')
    run(*occ, 'maintenance:data-fingerprint', timeout=120)
    require(all(state(unit) == b'active' for unit in (WEB, DB, CACHE)), 'service not active')


def write_record(path, value):
    with path.open('x') as stream:
        stream.write(value + '\n')
        stream.flush()
        os.fsync(stream.fileno())


def persist(root_fd, *directories):
    for path in directories:
        fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    os.fsync(root_fd)
    # Linux tracks filesystem writeback errors since open/last syncfs on this
    # descriptor. Reuse the directory fd opened before extraction, never reopen it.
    if ctypes.CDLL(None, use_errno=True).syncfs(root_fd) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def cutover(work, html, dump, timers, root_fd):
    require(work.stat().st_dev == html.stat().st_dev == dump.stat().st_dev == os.fstat(root_fd).st_dev,
            'recovery paths must share the Nextcloud filesystem')
    # This directory and the startup interlock survive interruption and reboot.
    PENDING.mkdir(mode=0o700)
    write_record(PENDING / 'source', work.name)
    write_record(PENDING / 'timers', ' '.join(timers))
    persist(root_fd, work, PENDING)
    for timer in timers:
        service('stop', timer)
    offline()
    for unit in (WEB, CACHE, DB):
        service('stop', unit)
    stopped()
    persist(root_fd, ROOT / 'html', ROOT / 'postgres')
    for name in ('html', 'postgres'):
        saved = (ROOT / name).rename(PENDING / name)
        persist(root_fd, saved, PENDING)
    (ROOT / 'postgres').mkdir(mode=0o700)
    persist(root_fd, ROOT / 'postgres')
    service('start', DB)
    import_database(dump)
    service('start', CACHE)
    html.rename(ROOT / 'html')
    persist(root_fd, ROOT / 'html', html.parent, ROOT / 'postgres')
    offline()
    # Permit the web start only for this boot while testing the new pair.
    PROBE.touch(exist_ok=False)
    try:
        try:
            service('start', WEB)
            check_web()
            offline()
        finally:
            PROBE.unlink()
        # Include the probe's writes before releasing the startup interlock.
        persist(root_fd, ROOT / 'html', ROOT / 'postgres')
    except BaseException:
        service('stop', WEB)
        raise
    previous = PENDING.rename(work / 'previous')
    persist(root_fd, previous, work)
    print('Previous data retained; check local access before reconnecting clients.', flush=True)
    for timer in timers:
        service('start', timer)


def confirm(snapshot):
    require(sys.stdin.isatty(), 'interactive private console required')
    print('Replace the Nextcloud files and database. Confirm offline isolation, trusted backup, '
          'matching images and secrets. Preserve the rollback directory.')
    require(input('Type RESTORE and the full independent snapshot ID: ') == 'RESTORE ' + snapshot,
            'confirmation declined')


def compatible(html):
    require(re.search(rb"(?m)^\$OC_VersionString = '35\.0\.4';\s*$", (html / 'version.php').read_bytes()),
            'expected a 35.0.4 snapshot; do not combine recovery and upgrade')
    stub = html / 'config/stonebark.config.php'
    require(not os.path.lexists(stub) or (not stub.is_symlink() and stub.is_file() and not stub.stat().st_size),
            'unsafe declarative config mount')
    require(html.stat().st_uid == 33 and (html / 'config/config.php').stat().st_uid == 33,
            'unexpected Nextcloud ownership')


def apply(cmd, args, size, root_fd):
    confirm(args.snapshot)
    offline()
    require(not os.path.lexists(PENDING) and not os.path.lexists(PROBE), 'unfinished restore; consult recovery runbook')
    mounts = run('findmnt', '-rno', 'TARGET').decode().splitlines()
    require(not any(m.startswith(str(ROOT) + '/') for m in mounts), 'nested Nextcloud mount')
    for path in (ROOT / 'html', ROOT / 'postgres'):
        require(path.resolve(strict=True) == path and path.is_dir() and path.stat().st_dev == ROOT.stat().st_dev,
                'expected ordinary volume directories')
    space(ROOT, size)
    work = Path(tempfile.mkdtemp(prefix='.recovery-', dir=ROOT))
    print('Preserve private staging/rollback path:', work, flush=True)
    write_record(work / 'snapshot', args.snapshot)
    target = work / 'files'
    target.mkdir(mode=0o700)
    html, dump = extract(cmd, args.snapshot, target)
    compatible(html)
    space(ROOT, dump.stat().st_size * 5)
    timers = []
    for timer in ('restic-backups-stonebark.timer', 'nextcloud-cron.timer'):
        status = state(timer)
        require(status in (b'inactive', b'active'), 'timer not settled')
        if status == b'active':
            timers.append(timer)
    cutover(work, html, dump, timers, root_fd)


def recover(cmd, args, root_fd):
    receipt = args.receipt
    require(receipt.resolve(strict=True) == receipt and receipt.is_file() and receipt.stat().st_uid == 0
            and not receipt.stat().st_mode & 0o077 and receipt.stat().st_size < 128, 'unsafe receipt')
    size = plan(cmd, args.snapshot, receipt.read_bytes())
    print('Nextcloud HTML and database dump from', args.snapshot, 'whole snapshot bytes:', size, flush=True)
    if args.dry_run:
        space(ROOT, size)
        extract(cmd, args.snapshot, ROOT / '.restore-plan', dry=True)
        print('Plan only: no files written, no service or application checks.')
        return
    if args.target:
        require(args.target.parent == STATE and re.fullmatch('export-[a-zA-Z0-9_-]+', args.target.name),
                'use /var/lib/stonebark-backup/export-NAME')
        check_target(args.target)
        space(STATE, size)
    run(*cmd, 'check', '--read-data', quiet=True)
    if args.target:
        export_fd = os.open(STATE, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            args.target.mkdir(mode=0o700)
            html, dump = extract(cmd, args.snapshot, args.target)
            persist(export_fd, args.target)
        finally:
            os.close(export_fd)
        print('Verified extraction only:', html, dump)
    else:
        apply(cmd, args, size, root_fd)


def main():
    args = parse(sys.argv[1:])
    require(os.geteuid() == 0, 'owner root access required')
    os.umask(0o077)
    os.chdir('/')
    trusted(ROOT)
    fd = os.open(ROOT, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        require(state(BACKUP) == b'inactive', 'backup not idle')
        cmd = repository()
        if args.command == 'list':
            for item in json.loads(run(*cmd, 'snapshots', '--json')):
                if item['paths'] == [str(CAPTURE)] and re.fullmatch(FULL, item['id']):
                    print(item['id'], ascii(item['time']))
        elif args.command == 'verify':
            run(*cmd, 'check', '--read-data', quiet=True)
            print('Repository data check passed; application recovery not tested.')
        else:
            recover(cmd, args, fd)
    finally:
        os.close(fd)


if __name__ == '__main__':
    try:
        main()
    except (KeyboardInterrupt, EOFError, OSError, ValueError, RuntimeError, KeyError,
            TypeError, subprocess.SubprocessError) as exc:
        reason = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        sys.exit(f'STOP: {reason}. Preserve all recovery paths and check the runbook before retrying.')
