"""Private helper: only the pinned launcher supplies the namespace and mounts."""
import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess as sp
import sys
import time

CAPTURE = Path('/var/lib/stonebark-backup/capture')
HTML = Path('/var/www/html')
PROBE = b'Stonebark recovery probe\n'


def require(ok):
    if not ok:
        raise ValueError('recovery check failed')


def run(*args, **kwargs):
    return sp.run(args, check=True, stdout=sp.PIPE, **kwargs).stdout


def start_database():
    run('initdb', '-D', '/tmp/pg', '-E', 'UTF8', '--auth=trust')
    run('pg_ctl', '-D', '/tmp/pg', '-l', '/tmp/postgres.log', '-o',
        '-k /tmp -h 127.0.0.1', '-w', 'start')
    run('createuser', '-h', '/tmp', 'cloud')
    run('createdb', '-h', '/tmp', '-O', 'cloud', 'nextcloud')


def seed(release, password):
    start_database()
    CAPTURE.mkdir(parents=True)
    shutil.copytree(release, HTML, symlinks=True)
    run('chmod', '-R', 'u+w', HTML)
    os.chdir(HTML)
    run('php', 'occ', 'maintenance:install', '--database=pgsql', '--database-host=127.0.0.1',
        '--database-name=nextcloud', '--database-user=cloud', '--database-pass=fixture',
        '--admin-user=fixture', '--admin-pass=' + password)
    (HTML / 'data/fixture/files/probe.txt').write_bytes(PROBE)
    run('php', 'occ', 'files:scan', '--path=fixture/files/probe.txt')
    run('pg_dump', '-h', '/tmp', '-Fc', '-f', CAPTURE / 'nextcloud.dump', 'nextcloud')
    os.chdir('/')
    HTML.rename(CAPTURE / 'nextcloud')
    kit = Path('/fixture')
    (kit / 'unlock').write_text(secrets.token_hex(32) + '\n')
    cmd = ['restic', '--no-cache', '-r', kit / 'stonebark', '-p', kit / 'unlock']
    run(*cmd, 'init')
    repo = json.loads(run(*cmd, 'cat', 'config'))['id']
    (CAPTURE / 'globals.sql').write_text('not part of this restore')
    run(*cmd, 'backup', '--tag', secrets.token_hex(16), CAPTURE)
    snapshot = json.loads(run(*cmd, 'snapshots', '--json'))[0]['id']
    (kit / 'stonebark.receipt').write_text(f'{snapshot} {int(time.time())}\n')
    # A newer, unrelated snapshot must not be used, even with a valid ID.
    run(*cmd, 'backup', CAPTURE / 'globals.sql')
    other, = [s['id'] for s in json.loads(run(*cmd, 'snapshots', '--json')) if s['id'] != snapshot]
    (kit / 'wrong').write_text(f'{other} {int(time.time())}\n')
    digest = hashlib.sha256(PROBE).hexdigest()
    (kit / 'expected').write_text(f'{repo}\n{snapshot}\nfixture\nprobe.txt\n{digest}\n')


def restore():
    repo, snapshot, *_ = Path('/expected').read_text().splitlines()
    require(re.fullmatch('[a-f0-9]{64}', repo) and re.fullmatch('[a-f0-9]{64}', snapshot))
    sys.path.insert(0, '/')
    import restore as recovery
    cmd = ['restic', '--no-cache', '--no-lock', '-r', '/repo', '-p', '/unlock']
    require(json.loads(run(*cmd, 'cat', 'config'))['id'] == repo)
    try:
        recovery.plan(cmd, snapshot, Path('/receipt').read_bytes())
    except recovery.ReceiptError:
        sys.exit(23)
    recovery.extract(cmd, snapshot, Path('/out'), dry=True)
    require(not any(Path('/out').iterdir()))
    run(*cmd, 'check', '--read-data')
    recovery.extract(cmd, snapshot, Path('/out'))


def dav(user, filename, password=None, data=None):
    headers = {'Host': '127.0.0.1:8080', 'X-Requested-With': 'XMLHttpRequest'}
    if password:
        token = base64.b64encode(f'{user}:{password}'.encode()).decode()
        headers['Authorization'] = 'Basic ' + token
    conn = http.client.HTTPConnection('127.0.0.1', 8080, timeout=30)
    conn.request('GET' if data is None else 'PUT', f'/remote.php/dav/files/{user}/{filename}', data, headers)
    response = conn.getresponse()
    body = response.read(1024)
    conn.close()
    if password is None:
        require(response.status == 401)
    elif data is not None:
        require(response.status == 201)
    else:
        require(response.status == 200 and body == PROBE)


def application(password):
    require(not Path('/unlock').exists() and not Path('/repo').exists())
    _, _, uid, name, digest = Path('/expected').read_text().splitlines()
    require(all(re.fullmatch('[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}', s) for s in (uid, name)))
    source = Path('/input') / CAPTURE.relative_to('/')
    tree = source / 'nextcloud'
    dump = source / 'nextcloud.dump'
    for path in (tree, dump, tree / 'config/config.php', tree / 'data' / uid / 'files' / name):
        require(path.resolve(strict=True) == path)
    canary = tree / 'data' / uid / 'files' / name
    require(set(source.iterdir()) == {tree, dump} and tree.is_dir() and dump.is_file())
    require(canary.is_file() and canary.stat().st_size > 0)
    with canary.open('rb') as f:
        require(hashlib.file_digest(f, 'sha256').hexdigest() == digest)
    start_database()
    run('pg_restore', '-h', '/tmp', '-U', 'cloud', '-d', 'nextcloud', '--no-owner',
        '--no-privileges', '--exit-on-error', dump)
    query = (b"SELECT count(*) FROM oc_filecache f JOIN oc_storages s ON s.numeric_id=f.storage "
             b"WHERE s.id=:'storage' AND f.path=:'path' AND f.size=:'size'::bigint;\n")
    require(run('psql', '-X', '-h', '/tmp', '-U', 'cloud', '-d', 'nextcloud', '-At',
                '-v', 'ON_ERROR_STOP=1', '-v', 'storage=home::' + uid, '-v', 'path=files/' + name,
                '-v', f'size={canary.stat().st_size}', input=query) == b'1\n')
    shutil.copytree(tree, HTML, symlinks=True)
    os.chdir(HTML)
    config = HTML / 'config/zzzz-rehearsal.config.php'
    with config.open('x') as out:
        out.write(r"""<?php
$CONFIG = [
  'dbtype'=>'pgsql', 'dbhost'=>'127.0.0.1', 'dbport'=>'5432', 'dbname'=>'nextcloud',
  'dbuser'=>'cloud', 'dbpassword'=>'', 'trusted_domains'=>['127.0.0.1:8080'],
  'overwrite.cli.url'=>'http://127.0.0.1:8080', 'overwriteprotocol'=>'http',
  'overwritehost'=>'127.0.0.1:8080', 'appstoreenabled'=>false, 'updatechecker'=>false,
  'redis'=>['host'=>'127.0.0.1', 'port'=>6379], 'memcache.locking'=>'\\OC\\Memcache\\Redis',
  'mail_smtphost'=>'127.0.0.1', 'mail_smtpport'=>1, 'logfile'=>'/tmp/nextcloud.log',
];
""")
    redis = sp.Popen(['redis-server', '--bind', '127.0.0.1', '--save', '', '--appendonly', 'no'])
    for _ in range(100):
        require(redis.poll() is None)
        if sp.run(['redis-cli', 'ping'], stdout=sp.PIPE).stdout.strip() == b'PONG':
            break
        time.sleep(.05)
    else:
        raise ValueError('Redis unavailable')
    status = json.loads(run('php', 'occ', 'status', '--output=json'))
    require(status['installed'] and status['versionstring'] == '35.0.4'
            and not status['maintenance'] and not status['needsDbUpgrade'])
    require(run('php', 'occ', 'config:system:get', 'datadirectory').strip() == b'/var/www/html/data')
    run('php', 'occ', 'background:cron')
    test_user = 'drill-' + secrets.token_hex(8)
    test_pass = secrets.token_hex(24)
    run('php', 'occ', 'user:add', '--password-from-env', test_user,
        env=dict(os.environ, OC_PASS=test_pass))
    server = sp.Popen(['php', '-S', '127.0.0.1:8080'])
    for _ in range(100):
        require(server.poll() is None)
        try:
            socket.create_connection(('127.0.0.1', 8080), timeout=1).close()
            break
        except ConnectionRefusedError:
            time.sleep(.05)
    dav(uid, name)
    if password:
        dav(uid, name, password)
    dav(test_user, 'check.txt', test_pass, PROBE)
    dav(test_user, 'check.txt', test_pass)


if __name__ == '__main__':
    require(__file__ == '/guest.py')
    require(os.getuid() == 1000 and {name for _, name in socket.if_nameindex()} == {'lo'})
    with Path('/etc/passwd').open('x') as f:
        f.write('operator:x:1000:1000:operator:/tmp:/bin/sh\n')
    Path('/etc/hosts').write_text('127.0.0.1 localhost\n')
    phase, release = sys.argv[1:]
    if phase == 'seed':
        seed(release, sys.stdin.read())
    elif phase == 'restore':
        restore()
    elif phase == 'application':
        application(sys.stdin.read())
    else:
        sys.exit(1)
