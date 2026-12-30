"""One private preparation per local system recipe."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import stat
import sys
import tempfile

import archive_cache
import devdsk
import evaluations
import linux_hosts
from diagnostics import detail, record, step
from m1_common import Failure, emit, preserve, require, store_location, validating_output
from prepare import validate_destination
from test_synthetic import MARKER, tool


@contextmanager
def fixture_parent():
    # This CLI owns its environment. Pass the fresh child, not this directory,
    # to every stage. An interrupted run must block the next use of the lane.
    lane = os.environ.get('ENV_CONFIG_FIXTURE_DIR')
    if lane is not None:
        os.environ['TMPDIR'] = lane
    parent = validate_destination(os.environ.get('TMPDIR', '') + '/store').parent
    store_location(parent)
    if lane is None:
        yield parent
        return
    require(not parent.is_relative_to(Path.cwd()), 'fixture directory inside checkout')
    fd = os.open(parent, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        require(os.path.samestat(os.fstat(fd), parent.lstat()) and not os.listdir(fd),
                'review retained fixture before reuse')
        yield parent
        require(os.path.samestat(os.fstat(fd), parent.lstat()) and not os.listdir(parent),
                'incomplete fixture release')
    finally:
        os.close(fd)


def check(mode, cache):
    try:
        bootstrap = os.environ.get('TMPDIR')
        with step('preflight'), preserve(fixture_parent()) as parent:
            options = ()
            if cache != 'off':
                archive_cache.validate(cache, parent, Path(bootstrap).resolve(strict=True) if bootstrap else parent)
                options = ('--archive-cache', cache)
            data = _check(mode, parent, options)
        with step('output'):
            emit(data)
        return mode
    except evaluations.PublicFailure:
        raise
    except Exception as error:
        raise Failure(f'{mode} {record(detail(error))}') from None


def _check(mode, parent, options):
    require(sys.platform == 'linux' and os.uname().machine == 'x86_64'
            and os.getuid() == os.geteuid() != 0, 'need non-root x86_64 Linux')
    capacity = os.statvfs(parent)
    require(capacity.f_bavail * capacity.f_frsize >= 6 * 1024**3 and
            (not capacity.f_files or capacity.f_favail >= 700000), 'insufficient scratch space')
    if mode != 'evaluation':
        require(not os.stat(tool('bwrap')).st_mode & (stat.S_ISUID | stat.S_ISGID), 'need rootless bwrap')
    evaluations.subreaper()
    keep = os.environ.get('KEEP_TEST_ARTIFACTS', '0') if 'ENV_CONFIG_FIXTURE_DIR' in os.environ else '0'
    require(keep in ('0', '1'), 'bad KEEP_TEST_ARTIFACTS')
    work = Path(tempfile.mkdtemp(prefix='systems.', dir=parent))
    try:
        before = work.lstat()
    except OSError:
        emit('check retained scratch (systems.*)\n', 2)
        raise
    released = False
    try:
        os.environ['TMPDIR'] = str(work)
        store = work / 'store'
        with step('schema'):
            with validating_output(evaluations.child, 'test_synthetic', root=work) as out:
                require(out == MARKER, 'incomplete schema test')
            evaluations.idle()
        with step('prepare'):
            with validating_output(evaluations.child, 'prepare', store, *options, root=work) as out:
                require(out == b'', 'unexpected preparation output')
            evaluations.idle()
        with step('prepared'):
            devdsk.prepared(str(store))
        data = b''
        if mode != 'linux-integration':
            with step('report'), validating_output(evaluations.child, 'evaluations', store,
                                                   root=work, timeout=1800) as data:
                evaluations.idle()
                for line, target in zip(data.splitlines(True), evaluations.TARGETS, strict=True):
                    devdsk.derivation(line, target)
        if mode != 'evaluation':
            with step('report'), validating_output(evaluations.child, 'linux_hosts', store,
                                                   root=work, timeout=900) as hosts:
                evaluations.idle()
                line = devdsk.record(store, hosts.partition(b'\n')[0] + b'\n', 'stonebark-hosts')
                out = (json.loads(line)['output'] + '\n').encode()
                require(hosts == linux_hosts.report(line, out), 'incomplete Linux integration')
            data += hosts
    except Failure as error:
        # Only the dedicated lane opts into failure teardown. Never retry a
        # failed cleanup, or release an interrupted or ambiguous run.
        if ('ENV_CONFIG_FIXTURE_DIR' in os.environ and keep == '0' and error.operation != 'cleanup'
                and error.reason in ('exit', 'stderr', 'invalid')):
            try:
                evaluations.cleanup(work, before)
                released = True
            except Exception:
                pass  # Keep the original stage diagnostic even if teardown fails.
        raise
    else:
        with step('cleanup'):
            require(keep == '0', 'retention requested')
            evaluations.cleanup(work, before)
            released = True
    finally:
        if not released:
            try:
                emit('check retained scratch (systems.*)\n', 2)
            except (Failure, OSError):
                pass
    return data
