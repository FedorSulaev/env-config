"""Launch distinct, unprivileged mount, network and PID namespaces per step."""
import os
from pathlib import Path
import resource
import secrets
import subprocess
import sys
import tempfile


def main():
    bwrap, closure, path, release, guest, restore, *args = sys.argv[1:]
    if os.getuid() == 0 or args != ['--self-test']:
        sys.exit('Run unprivileged with --self-test (synthetic fixtures only)')
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.umask(0o077)
    sandbox = [bwrap, '--unshare-all', '--unshare-user', '--disable-userns',
               '--uid', '1000', '--gid', '1000', '--cap-drop', 'ALL', '--new-session',
               '--die-with-parent', '--proc', '/proc', '--dev', '/dev', '--dir', '/etc',
               '--tmpfs', '/tmp', '--chdir', '/', '--clearenv', '--setenv', 'PATH', path,
               '--setenv', 'HOME', '/tmp', '--setenv', 'LC_ALL', 'C',
               '--symlink', next(p + '/bash' for p in path.split(':') if Path(p, 'bash').exists()), '/bin/sh',
               '--ro-bind', guest, '/guest.py', '--ro-bind', restore, '/restore.py']
    for store in Path(closure).read_text().splitlines():
        sandbox.extend(['--ro-bind', store, store])

    def run(phase, *mounts, token=b'', expected=0):
        command = [*sandbox, *mounts, '--', 'python3', '-IB', '/guest.py', phase, release]
        proc = subprocess.run(command, input=token, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=3600)
        if proc.returncode != expected:
            sys.exit(f'STOP: {phase} failed ({proc.returncode})')

    scratch = Path(os.environ['TMPDIR'])
    with tempfile.TemporaryDirectory(dir=scratch) as work:
        out = Path(work, 'restore')
        out.mkdir()
        media = Path(work, 'fixture')
        media.mkdir()
        token = secrets.token_hex(24).encode()
        run('seed', '--bind', media, '/fixture', token=token)
        inputs = ['--ro-bind', media / 'stonebark', '/repo',
                  '--ro-bind', media / 'unlock', '/unlock',
                  '--ro-bind', media / 'expected', '/expected', '--bind', out, '/out']
        run('restore', *inputs, '--ro-bind', media / 'wrong', '/receipt', expected=23)
        if any(out.iterdir()):
            sys.exit('STOP: invalid receipt allowed writes')
        print('PASS rejected wrong receipt', flush=True)
        run('restore', *inputs, '--ro-bind', media / 'stonebark.receipt', '/receipt')
        print('PASS repository, receipt and verified restore', flush=True)
        run('application', '--ro-bind', out, '/input',
            '--ro-bind', media / 'expected', '/expected', token=token)
    print('PASS restored DAV canary')
    print('PASS restored file and catalog; PASS disposable login and access denial; PASS cleanup')


if __name__ == '__main__':
    try:
        main()
    except (OSError, subprocess.TimeoutExpired):
        sys.exit('STOP: sandbox or cleanup failure; discard the isolated environment')
