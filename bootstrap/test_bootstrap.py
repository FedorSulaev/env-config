"""Run with ./tools/run python3 -I -B bootstrap/test_bootstrap.py.

Exercise only the input guards and command construction, never the bootstrap
entry point. Bash gets synthetic inputs, no inherited environment or tool PATH.
"""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name('bootstrap.sh').read_text()
BASH = shutil.which('bash')


def between(start, end):
    _, marker, rest = SCRIPT.partition(start)
    if not marker or end not in rest:
        raise ValueError(f'Cannot isolate {start!r}')
    return rest.split(end, 1)[0]


def run_fragment(cwd, fragment, **inputs):
    return subprocess.run(
        [BASH, '--noprofile', '--norc', '-euc', fragment], cwd=cwd,
        env={'PATH': '/dev/null', 'LC_ALL': 'C', **inputs},
        capture_output=True, text=True, timeout=5,
    )


class BootstrapTests(unittest.TestCase):
    def test_rebuild_argv(self):
        arrays = between('# SSH Commands\n', 'ssh_root_cmd=')
        rebuild = between('"Rebuilding env-config on $target_hostname"\n', '\n    fi\nelse')
        fragment = 'ssh() { printf "%s\\0" "$@"; }\n' + arrays + rebuild
        with tempfile.TemporaryDirectory(prefix='bootstrap test ') as tmp:
            inputs = dict(HOME=tmp, ssh_port='2202', ssh_key=f'{tmp}/key *',
                          target_user='test', target_destination='example.invalid',
                          nix_src_path='./')
            result = run_fragment(tmp, fragment, target_hostname='node-1', **inputs)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.split('\0'), [
                '-o', 'ControlMaster=auto', '-o', 'ControlPersist=60',
                '-o', f'ControlPath={tmp}/.ssh/cm-%r@%h:%p',
                '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=no',
                '-o', 'UserKnownHostsFile=/dev/null', '-i', inputs['ssh_key'],
                '-o', 'Port=2202', '-t', 'test@example.invalid',
                'cd ./env-config && sudo nixos-rebuild --impure --show-trace '
                '--flake .#node-1 switch', '',
            ])
            for name in ('bad name', 'bad;name', 'bad\nname', 'bad$(name)', "bad'name"):
                with self.subTest(host=name):
                    result = run_fragment(tmp, fragment, target_hostname=name, **inputs)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('Invalid hostname', result.stderr)
                    self.assertEqual(result.stdout, '')

    def test_explicit_checkout_before_key_setup_or_copy(self):
        helper = between('    export age_secret_key\n}\n', 'function sops_setup_user_age_key()')
        guards = {
            'key': between('"Generate user age key?"; then', '    sops_setup_user_age_key '),
            'copy': between('env-secrets to $target_hostname?"; then', '    green '),
        }
        with tempfile.TemporaryDirectory(prefix='bootstrap test ') as tmp:
            repo = Path(tmp) / 'env-config'
            repo.mkdir()
            sibling = repo.parent / 'env-secrets'
            sibling.mkdir()
            config = sibling / '.sops.yaml'
            config.touch()
            other = repo / 'different.yaml'
            other.touch()
            for name, guard in guards.items():
                fragment = 'git_root=$PWD\n' + helper + guard + '\nprintf "%s" "${nix_secrets_dir-}"'
                for path in (None, '', str(repo), str(config), str(repo / 'missing')):
                    with self.subTest(branch=name, invalid=path):
                        inputs = {} if path is None else {'nix_secrets_dir': path}
                        result = run_fragment(repo, fragment, SOPS_FILE=str(config), **inputs)
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn('nix_secrets_dir', result.stderr)
                inputs = {'nix_secrets_dir': str(sibling)}
                if name == 'key':
                    for extra in ({}, {'SOPS_FILE': ''}, {'SOPS_FILE': str(other)}):
                        with self.subTest(config=extra):
                            result = run_fragment(repo, fragment, **inputs, **extra)
                            self.assertNotEqual(result.returncode, 0)
                            self.assertIn('SOPS_FILE', result.stderr)
                    inputs['SOPS_FILE'] = str(config)
                for path in (str(sibling), '../env-secrets'):
                    inputs['nix_secrets_dir'] = path
                    result = run_fragment(repo, fragment, **inputs)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, path)


if __name__ == '__main__':
    unittest.main()
