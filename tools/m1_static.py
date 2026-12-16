"""Static M1 gate. Never execute the inspected files."""
import os
import re

from m1_common import capture, checked, emit, one_json, regular, require, tracked

BASE = '4286b1350c4716de98d58fd0720220ecb1dd55b5'


def known(tool, path, row):
    prefix = os.fsencode('./' + path)
    if tool == 'nixfmt':
        return row == prefix + b': not formatted'
    if tool == 'statix':
        return re.fullmatch(re.escape(prefix) + rb'>[0-9].*:W:.*', row)

    item = one_json(row)
    return (item['file'] == './' + path and item['results'] and
            all(w['message'].startswith('Unused ') for w in item['results']))


def lint(path, *cmd):
    result = capture(*cmd, './' + path)
    report = result.stdout + result.stderr
    if result.returncode == 0:
        return 0
    emit(report, 2)
    require(result.returncode == 1 and report and
            all(known(cmd[0], path, line) for line in report.removesuffix(b'\n').split(b'\n')),
            f'{cmd[0]} failed on {path} (exit {result.returncode})', 2)
    blob = checked('git', 'hash-object', '--no-filters', '--', path)
    require(re.fullmatch(rb'[0-9a-f]{40}\n', blob), 'invalid blob ID', 2)
    base = capture('git', 'rev-parse', '--verify', '-q', BASE + ':' + path)
    if base.returncode == 0 and base.stdout == blob and not base.stderr:
        return 1
    require(base.returncode in (0, 1) and not base.stderr and not (base.returncode and base.stdout),
            f'Cannot verify base path: {path} (exit {base.returncode})', base.returncode)
    emit(f'FAIL: {cmd[0]} on new or changed file: {path}\n', 2)
    return -1


def check(args):
    os.environ.update(LC_ALL='C', GIT_NO_LAZY_FETCH='1')
    require(len(args) == 1, 'expected a static check name', 2)
    mode, = args
    require(mode in ('parse', 'fmt-check', 'lint'), f'Unknown check: {mode}', 2)
    if mode != 'parse':
        checked('git', 'cat-file', '-e', BASE + '^{commit}')
    count = 0
    checks = []
    for path in tracked():
        if not path.endswith('.nix'):
            continue
        regular(path, 'Expected a regular tracked file', 2)
        if mode == 'parse':
            checked('nix-instantiate', '--parse', './' + path)
        elif mode == 'fmt-check':
            checks.append(lint(path, 'nixfmt', '--check'))
        else:
            checks.append(lint(path, 'statix', 'check', '--format', 'errfmt'))
            checks.append(lint(path, 'deadnix', '--fail', '--output-format', 'json'))
        count += 1
    emit(f'{mode}: {count} files checked; {checks.count(1)} failing tool/file pairs unchanged from base\n')
    require(count and -1 not in checks, '')
    return mode
