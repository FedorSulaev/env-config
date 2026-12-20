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
from m1_common import emit, require
from prepare import validate_destination
from test_synthetic import MARKER, tool


def check(mode):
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
        require(evaluations.child('test_synthetic', root=work) == MARKER, 'incomplete schema test')
        evaluations.idle()
        require(evaluations.child('prepare', store, root=work) == b'', 'unexpected preparation output')
        evaluations.idle()
        devdsk.prepared(str(store))
        data = b''
        if mode != 'linux-integration':
            data = evaluations.child('evaluations', store, root=work, timeout=1800)
            evaluations.idle()
            for line, target in zip(data.splitlines(True), evaluations.TARGETS, strict=True):
                devdsk.derivation(line, target)
        if mode != 'evaluation':
            hosts = evaluations.child('linux_hosts', store, root=work, timeout=900)
            evaluations.idle()
            line = devdsk.record(store, hosts.partition(b'\n')[0] + b'\n', 'stonebark-hosts')
            out = (json.loads(line)['output'] + '\n').encode()
            require(hosts == linux_hosts.report(line, out), 'incomplete Linux integration')
            data += hosts
        evaluations.cleanup(work, before)
    except BaseException:
        emit(f'{mode}: check retained scratch {work}\n', 2)
        raise
    emit(data)
    return mode
