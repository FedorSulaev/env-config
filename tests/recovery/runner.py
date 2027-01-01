"""Launch distinct, unprivileged mount, network and PID namespaces per step."""
import os
from pathlib import Path
import resource
import secrets
import socket
import subprocess
import sys
import tempfile


def private(path, modes):
    return (path.resolve(strict=True) == path and path.stat().st_uid == os.getuid()
            and path.stat().st_mode & 0o7777 in modes)


def check_copy(media, controls):
    if {name for _, name in socket.if_nameindex()} != {'lo'}:
        sys.exit('STOP: use a disposable offline recovery VM without network adapters')
    if not private(controls, {0o700}) or not controls.is_dir():
        sys.exit('STOP: private control directory required')
    for path in (controls / 'unlock', controls / 'expected'):
        if not private(path, {0o400, 0o600}) or not path.is_file():
            sys.exit('STOP: private control file required')
    repo, receipt = media / 'stonebark', media / 'stonebark.receipt'
    for path in (repo, receipt):
        if path.resolve(strict=True) != path or not os.statvfs(path).f_flag & os.ST_RDONLY:
            sys.exit('STOP: detached read-only media required')
    if not repo.is_dir() or not receipt.is_file():
        sys.exit('STOP: incomplete copy')


def main():
    bwrap, closure, path, release, guest, *args = sys.argv[1:]
    if os.getuid() == 0 or args not in (['--self-test'], ['--copy']):
        sys.exit('Run unprivileged with --self-test or --copy')
    synthetic = args == ['--self-test']
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.umask(0o077)
    sandbox = [bwrap, '--unshare-all', '--unshare-user', '--disable-userns',
               '--uid', '1000', '--gid', '1000', '--cap-drop', 'ALL', '--new-session',
               '--die-with-parent', '--proc', '/proc', '--dev', '/dev', '--dir', '/etc',
               '--tmpfs', '/tmp', '--chdir', '/', '--clearenv', '--setenv', 'PATH', path,
               '--setenv', 'HOME', '/tmp', '--setenv', 'LC_ALL', 'C',
               '--symlink', next(p + '/bash' for p in path.split(':') if Path(p, 'bash').exists()), '/bin/sh',
               '--ro-bind', guest, '/guest.py']
    for store in Path(closure).read_text().splitlines():
        sandbox.extend(['--ro-bind', store, store])

    def run(phase, *mounts, token=b'', expected=0):
        command = [*sandbox, *mounts, '--', 'python3', '-IB', '/guest.py', phase, release]
        proc = subprocess.run(command, input=token, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=3600)
        if proc.returncode != expected:
            sys.exit(f'STOP: {phase} failed ({proc.returncode})')

    scratch = Path(os.environ['TMPDIR'])
    if not synthetic:
        if not private(scratch, {0o700}) or not scratch.is_dir():
            sys.exit('STOP: use a private scratch directory')
        media = Path('/mnt/recovery')
        controls = Path('/run/stonebark-rehearsal')
        check_copy(media, controls)
    with tempfile.TemporaryDirectory(dir=scratch) as work:
        out = Path(work, 'restore')
        out.mkdir()
        token = b''
        if synthetic:
            media = Path(work, 'fixture')
            media.mkdir()
            controls = media
            token = secrets.token_hex(24).encode()
            run('seed', '--bind', media, '/fixture', token=token)
        inputs = ['--ro-bind', media / 'stonebark', '/repo',
                  '--ro-bind', controls / 'unlock', '/unlock',
                  '--ro-bind', controls / 'expected', '/expected', '--bind', out, '/out']
        if synthetic:
            run('restore', *inputs, '--ro-bind', media / 'wrong', '/receipt', expected=23)
            if any(out.iterdir()):
                sys.exit('STOP: invalid receipt allowed writes')
            print('PASS rejected wrong receipt', flush=True)
        run('restore', *inputs, '--ro-bind', media / 'stonebark.receipt', '/receipt')
        print('PASS repository, receipt and verified restore', flush=True)
        run('application', '--ro-bind', out, '/input',
            '--ro-bind', controls / 'expected', '/expected', token=token)
    if synthetic:
        print('PASS restored DAV canary')
    print('PASS restored file and catalog; PASS disposable login and access denial; PASS cleanup')


if __name__ == '__main__':
    try:
        main()
    except (OSError, subprocess.TimeoutExpired):
        sys.exit('STOP: sandbox or cleanup failure; discard the isolated environment')
