"""Exercise the real just recipes under ./tools/run, without a commit or flake."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
NIX = ('parse', 'fmt-check', 'lint')
WORKFLOW = '.github/workflows/check.yml'
VALID = 'on: pull_request\njobs:\n  test:\n    runs-on: ubuntu-24.04\n    steps:\n      - run: true-command\n'


class HostedRuntime(unittest.TestCase):
    def test_compare_before_exec(self):
        import ci_runtime as ci
        root = Path(shutil.which('nix')).parents[1]
        good = os.fsencode(root) + b'\n'
        result = subprocess.CompletedProcess([], 0, good, b'')
        for gate in ('evaluation', 'linux-integration'):
            with mock.patch.object(ci, 'check_store'), mock.patch.object(ci, 'run_process', return_value=result) as run, \
                    mock.patch.object(os, 'execv') as launch:
                ci.main([gate, 'github-hosted', 'true'])
                self.assertEqual([call.args[-3:] for call in run.call_args_list], [
                    ('local', '-qR', root), ('local?read-only=true', '-qR', root)])
                for call in run.call_args_list:
                    self.assertEqual(set(call.kwargs['env']), {'HOME', 'NIX_CONF_DIR', 'TMPDIR'})
                launch.assert_called_once_with(shutil.which('just'), ['just', gate])

    def test_refuse_bad_closure(self):
        import ci_runtime as ci
        good = os.fsencode(Path(shutil.which('nix')).parents[1]) + b'\n'
        other = b'/nix/store/' + b'0' * 32 + b'-other\n'
        valid = subprocess.CompletedProcess([], 0, good, b'')
        for code, output, error in ((1, good, b''), (0, good, b'warning'), (0, b'', b''),
                                    (0, other, b''), (0, good + b'/etc\n', b''), (0, good[:-1], b''),
                                    (0, good * 2, b''), (0, good + other, b'')):
            bad = subprocess.CompletedProcess([], code, output, error)
            pairs = [(bad, valid), (valid, bad)]
            if output != good + other:  # Two valid but different closures must disagree.
                pairs.append((bad, bad))
            for pair in pairs:
                with self.subTest(pair=pair), mock.patch.object(ci, 'check_store'), \
                        mock.patch.object(ci, 'run_process', side_effect=pair), mock.patch.object(os, 'execv') as launch:
                    with self.assertRaises(ci.Failure):
                        ci.main(['evaluation', 'github-hosted', 'true'])
                    launch.assert_not_called()

    def test_refuse_unexpected_context(self):
        import ci_runtime as ci
        with mock.patch.object(ci, 'run_process') as run, mock.patch.object(os, 'execv') as launch:
            for args in ([], ['static', 'github-hosted', 'true'], ['evaluation', 'self-hosted', 'true'],
                         ['evaluation', 'github-hosted', 'false'], ['check', 'github-hosted', 'true']):
                with self.assertRaises(ci.Failure):
                    ci.main(args)
            with mock.patch.object(os, 'getuid', return_value=0), self.assertRaises(ci.Failure):
                ci.main(['evaluation', 'github-hosted', 'true'])
            run.assert_not_called()
            launch.assert_not_called()

    def test_refuse_shared_store(self):
        import ci_runtime as ci
        owned = mock.Mock(st_uid=os.getuid(), st_nlink=1)
        foreign = mock.Mock(st_uid=0, st_nlink=1)
        for owner, daemon in ((owned, True), (foreign, False)):
            with mock.patch.object(ci, 'regular'), mock.patch.object(Path, 'is_dir', return_value=True), \
                    mock.patch.object(Path, 'is_symlink', return_value=False), mock.patch.object(Path, 'stat', return_value=owner), \
                    mock.patch.object(os, 'access', return_value=True), mock.patch.object(os.path, 'lexists', return_value=daemon), \
                    mock.patch.object(ci, 'run_process') as run, self.assertRaises(ci.Failure):
                ci.main(['evaluation', 'github-hosted', 'true'])
            run.assert_not_called()

    def test_workflow_routes_only_system_jobs_through_preparation(self):
        workflow = (ROOT / WORKFLOW).read_text()
        self.assertLess(workflow.index('[[ ! -e /nix/var/nix/db && ! -L /nix/var/nix/db ]]'),
                        workflow.index('uses: nixbuild/'))
        body = workflow.split('          sample\n')[-1]
        self.assertIn('args=(just static)', body)
        self.assertIn('args=(python3 -I -B tools/ci_runtime.py "$GATE" "$RUNNER_ENVIRONMENT" "$GITHUB_ACTIONS")', body)
        self.assertIn('env -i HOME="$work/home" TMPDIR="$work" PATH="$PATH" ./tools/run "${args[@]}" &', body)


class StaticChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='static checks ')
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / 'repo'
        (self.repo / 'tools').mkdir(parents=True)
        self.env = dict(PATH=os.environ['PATH'], HOME=tmp.name, TMPDIR=tmp.name,
                        GIT_CONFIG_NOSYSTEM='1', LC_ALL='C')
        self.assertFalse((ROOT / 'tools').is_symlink())
        for name in ('justfile', 'tools/m1.py', 'tools/m1_common.py', 'tools/m1_static.py'):
            src = ROOT / name
            self.assertFalse(src.is_symlink())
            shutil.copyfile(src, self.repo / name)
        self.git('init', '-q', '--template=')

    def git(self, *args, data=None):
        return subprocess.run(
            ['git', *args], cwd=self.repo, env=self.env, input=data, text=True,
            stdout=subprocess.PIPE, check=True, timeout=10,
        ).stdout.strip()

    def track(self, name, contents):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents)
        self.git('add', '--', name)
        return path

    def just(self, *args):
        result = subprocess.run(
            ['just', *args], cwd=self.repo, env=self.env,
            capture_output=True, text=True, timeout=60,
        )
        self.assertFalse((self.repo / 'ran').exists(), 'executed a shell input')
        return result

    def check(self, recipe, *, count=None, error=None):
        result = self.just(recipe)
        if error is not None:
            self.assertNotEqual(result.returncode, 0, result)
            self.assertIn(error, result.stderr, result)
            self.assertEqual(result.stdout, '')
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, '')
            self.assertEqual(result.stdout, f'{recipe}: {count} files checked\n')
        return result

    def test_no_matching_inputs(self):
        self.track('README.md', 'text\n')
        (self.repo / 'untracked.nix').write_text('{ }\n')
        (self.repo / 'untracked.sh').write_text('true\n')
        for recipe in NIX:
            self.check(recipe, error='no tracked Nix files')
        self.check('shell-check', error='no tracked shell files')

    def test_strict_nix(self):
        self.track('good.nix', '{ }\n')
        name = 'dir with spaces/.x.nix'
        hidden = self.track(name, '{ }\n')
        for recipe in NIX:
            self.check(recipe, count=2)
        for recipe, contents, diagnostic in (
            ('parse', 'let', 'syntax error'),
            ('fmt-check', '{a=1;}', 'not formatted'),
            ('lint', 'x: { x = x; }', 'manual_inherit'),
            ('lint', 'let unused = 1; in {}', 'Unused'),
        ):
            with self.subTest(recipe=recipe, diagnostic=diagnostic):
                hidden.write_text(contents + '\n')  # Index selects paths, not bytes.
                self.check(recipe, error=diagnostic)
                self.git('add', '--', name)
                self.check(recipe, error=diagnostic)
                self.track(name, '{ }\n')

    def test_literal_dot_nix(self):
        self.track('good.nix', '{ }\n')
        for name in ('.nix', 'nested/.nix'):
            self.track(name, '{ }\n')
            self.check('lint', error=f'statix skips files named .nix; rename {name!r}')
            self.git('rm', '--cached', '--', name)
        self.check('lint', count=1)

    def test_unmerged_paths(self):
        self.track('example.nix', '{ }\n')
        self.track('README.md', 'text\n')
        for name in ('README.md', 'example.nix'):
            blob = self.git('hash-object', name)
            self.git('update-index', '--index-info', data=(
                f'0 {"0" * len(blob)}\t{name}\n'
                f'100644 {blob} 2\t{name}\n100644 {blob} 3\t{name}\n'
            ))
            stages = self.git('ls-files', '-u', '--', name).splitlines()
            self.assertEqual([row.split()[2] for row in stages], ['2', '3'])
            for recipe in NIX:
                if name == 'README.md':
                    self.check(recipe, count=1)
                else:
                    self.check(recipe, error='duplicate tracked Nix path')
            self.git('add', '--', name)
        for recipe in NIX:
            self.check(recipe, count=1)

    def test_shell_selection_and_dialect(self):
        self.track('fragment.sh', 'arr=(one); echo "${arr[0]}"; : > ran\n')
        self.track('ignore', '#!/usr/bin/env python3 bash\nif then\n')
        hook = self.track('dir/.hook', '#!/usr/bin/env bash\n: > ran\n')
        hook.chmod(0o700)
        self.check('shell-check', count=2)
        for command, shell in (('/bin/bash', 'bash'), ('/usr/bin/env -S -- X=1 sh', 'sh')):
            hook.write_text(f'#!{command}\nif then\n')
            failure = self.check('shell-check', error=f"('{shell}', '-n', './dir/.hook'): exit")
            self.assertIn('syntax error', failure.stderr.lower())
        hook.write_text('#!/bin/sh\n[[ -f foo ]]\n')
        self.check('shell-check', error='SC3010')
        hook.write_text('#!/usr/bin/env bash\necho $1\n')
        self.check('shell-check', error='SC2086')

    def test_missing_or_unsupported_interpreter(self):
        self.track('good.bash', 'true\n')
        for command in ('', '/bin/', '/usr/bin/env', '/usr/bin/env -S -- X=1',
                        '/usr/bin/env -u X sh', '/usr/bin/env "sh"'):
            with self.subTest(command=command):
                self.track('.hook', f'#!{command}\ntrue\n')
                self.check('shell-check', error="shebang: '.hook'")

    def workflow(self):
        self.track('example.nix', '{ }\n')
        self.track('example.sh', 'true\n')
        return self.track(WORKFLOW, VALID)

    def rejected(self, error):
        result = self.just('static')
        self.assertNotEqual(result.returncode, 0, result)
        self.assertIn(error, result.stderr, result)
        self.assertTrue(result.stdout.endswith('shell-check: 1 files checked\n'), result)

    def test_hosted_runners(self):
        # Pin the complete job header: an extra matrix axis multiplies the jobs.
        workflow = (ROOT / WORKFLOW).read_text()
        header, steps, body = workflow.partition('    steps:\n')
        self.assertEqual(header.partition('\njobs:\n')[2], '''  check:
    name: env-config / ${{ matrix.gate }}
    runs-on: ${{ matrix.runner }}
    timeout-minutes: 25
    strategy:
      fail-fast: false
      matrix:
        include:
          - gate: static
            runner: ubuntu-24.04
          - gate: evaluation
            runner: ubuntu-22.04
          - gate: linux-integration
            runner: ubuntu-22.04
''')
        self.assertTrue(steps)
        self.assertIn('          GATE: ${{ matrix.gate }}\n', body)

    def test_workflow(self):
        path = self.workflow()
        for contents, error in [('on: [', 'syntax-check'),
                                (VALID.replace('runs-on', 'runz-on'), 'runz-on')]:
            path.write_text(contents)
            self.rejected(error)
        path.unlink()
        self.rejected('check.yml')
        path.symlink_to(self.repo / 'example.sh')
        self.rejected('expected a regular file')
        path.unlink()
        path.write_text(VALID)
        link = self.repo / 'duplicate'
        link.hardlink_to(path)
        self.rejected('multiple links')
        link.unlink()
        self.git('rm', '--cached', WORKFLOW)
        self.rejected('expected one tracked workflow')
        self.git('add', WORKFLOW)
        path.parent.rename(self.repo / 'saved')
        path.parent.symlink_to(self.repo / 'saved')
        self.rejected('expected a directory')

    def test_workflow_config(self):
        self.workflow()
        config = self.repo / '.github/actionlint.yaml'
        config.write_text('self-hosted-runner: {labels: []}\n')
        self.rejected('expected tracked config')
        config.unlink()
        config.symlink_to('absent')
        self.rejected('expected a regular file')

    def test_actionlint_completion(self):
        self.workflow()
        wrapper = self.repo / 'actionlint'
        self.env['PATH'] = str(self.repo) + os.pathsep + self.env['PATH']
        for body in ('exit 0', 'exit 73', 'echo verbose: Linting >&2',
                     'echo verbose: Found total 0 errors in 1 ms for other.yml >&2',
                     '"$REAL" "$@"; exit 73', '"$REAL" "$@"; echo extra',
                     'echo verbose: Found total 0 errors in 1 ms for "$2" >&2'):
            with self.subTest(body=body):
                self.env['REAL'] = shutil.which('actionlint')
                wrapper.write_text('#!/bin/sh\n' + body + '\n')
                wrapper.chmod(0o700)
                self.rejected('actionlint')

    def test_workflow_acknowledgement(self):
        self.workflow()
        with (self.repo / 'tools/m1_static.py').open('a') as runner:
            runner.write('\ndef check_workflow():\n    print("workflow")\n    raise SystemExit(0)\n')
        result = self.just('static')
        self.assertTrue(result.stdout.endswith('workflow\n'))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('recipe `static` failed', result.stderr)

    def test_static(self):
        self.track(WORKFLOW, VALID)
        self.track('example.nix', '{ }\n')
        self.track('example.sh', ': > ran\n')
        gates = (*NIX, 'shell-check')
        expected = ''.join(self.check(gate, count=1).stdout for gate in gates)
        result = self.just('static')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assertEqual(result.stdout, expected)

    def test_static_stops_at_failing_check(self):
        shell = ': > ran\n'
        completed = ''
        for gate, nix, script, diagnostic in (
            ('parse', 'let\n', shell, 'syntax error'),
            ('fmt-check', '{a=1;}\n', shell, 'not formatted'),
            ('lint', 'let\n  unused = 1;\nin\n{ }\n', shell, 'Unused'),
            ('shell-check', '{ }\n', shell + 'echo $1\n', 'SC2086'),
        ):
            with self.subTest(gate=gate):
                self.track('example.nix', nix)
                self.track('example.sh', script)
                failure = self.check(gate, error=diagnostic)
                result = self.just('static')
                self.assertEqual(result.returncode, failure.returncode, result)
                self.assertEqual(result.stderr, failure.stderr)
                self.assertEqual(result.stdout, completed)
            completed += f'{gate}: 1 files checked\n'

    def test_zero_exit_without_completion(self):
        self.track('good.nix', '{ }\n')
        self.track('good.sh', 'true\n')
        for recipe in (*NIX, 'shell-check', 'static'):
            gate = 'parse' if recipe == 'static' else recipe
            # Even printing the correct name on stdout is not an acknowledgement.
            for command, output in (('true', ''), ('echo', gate + '\n')):
                with self.subTest(recipe=recipe, command=command):
                    result = self.just('--set', 'm1', command, recipe)
                    self.assertEqual(result.stdout, output)
                    self.assertEqual(result.returncode, 1, result)
                    self.assertIn(f'recipe `{gate}` failed on line', result.stderr)


if __name__ == '__main__':
    unittest.main()
