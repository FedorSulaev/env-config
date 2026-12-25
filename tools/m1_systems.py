"""One private preparation per local system recipe."""
import json
import os
from pathlib import Path
import stat
import sys
import tempfile

import devdsk
import evaluations
import linux_hosts
from diagnostics import detail, record, step
from m1_common import Failure, emit, require, validating_output
from prepare import validate_destination
from test_synthetic import MARKER, tool


def check(mode):
    try:
        with step('preflight'):
            return _check(mode)
    except evaluations.PublicFailure:
        raise
    except Exception as error:
        raise Failure(f'{mode} {record(detail(error))}') from None


def _check(mode):
    require(sys.platform == 'linux' and os.uname().machine == 'x86_64'
            and os.getuid() == os.geteuid() != 0, 'need non-root x86_64 Linux')
    parent = validate_destination(os.environ.get('TMPDIR', '') + '/store').parent
    capacity = os.statvfs(parent)
    require(capacity.f_bavail * capacity.f_frsize >= 6 * 1024**3 and
            (not capacity.f_files or capacity.f_favail >= 700000), 'insufficient scratch space')
    if mode != 'evaluation':
        require(not os.stat(tool('bwrap')).st_mode & (stat.S_ISUID | stat.S_ISGID), 'need rootless bwrap')
    evaluations.subreaper()
    work = Path(tempfile.mkdtemp(prefix='systems.', dir=parent))
    try:
        before = work.lstat()
        os.environ['TMPDIR'] = str(work)
        store = work / 'store'
        with step('schema'):
            with validating_output(evaluations.child, 'test_synthetic', root=work) as out:
                require(out == MARKER, 'incomplete schema test')
            evaluations.idle()
        with step('prepare'):
            with validating_output(evaluations.child, 'prepare', store, root=work) as out:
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
        with step('cleanup'):
            evaluations.cleanup(work, before)
    except BaseException:
        try:
            emit('check retained scratch (systems.*)\n', 2)
        except (Failure, OSError):
            pass
        raise
    with step('output'):
        emit(data)
    return mode
