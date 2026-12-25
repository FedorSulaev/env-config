"""Failure-only records for the trusted system wrappers, never tool output."""
from contextlib import contextmanager
import os
import sys

from m1_common import Failure
from test_synthetic import SCHEMA_ERRORS


def detail(error):
    if isinstance(error, Failure):
        return error
    if not hasattr(error, 'm1_failure'):
        reason = 'unknown'
        if isinstance(error, OSError):
            reason = 'timeout' if isinstance(error, TimeoutError) else 'io'
        elif isinstance(error, ValueError):
            reason = 'invalid'
        error.m1_failure = Failure('system check failed', reason=reason)
    return error.m1_failure


@contextmanager
def step(operation, target='-', *, trace='-'):
    # Annotate during unwind. Preserve exception types for local callers and
    # negative controls; outer layers fill only missing context.
    try:
        yield
    except Exception as error:
        failure = detail(error)
        if failure.operation == '-':
            failure.operation = operation
            if failure.trace == '-':
                failure.trace = trace
        if failure.target == '-':
            failure.target = target
        raise


TARGETS = ('DevDsk', 'stonebark', 'iso', 'breezora')
ISOLATED = {'path-info', 'verify', 'add', 'hash', 'positive', 'negative'}
SHARED = ISOLATED | {'prepared', 'projection', 'inventory', 'snapshot', 'runtime', 'evaluate'}
VIEWS = {'copy', 'devdsk', 'record', 'cleanup'}
HOSTS = {'hosts', 'dependencies', 'signatures', 'build', 'hosts-file', 'closure',
         'lookup-absent', 'lookup-wrong', 'lookup'}
PREP = {'destination', 'projection', 'download', 'import', 'inventory', 'verify-pins', 'marker'}
BATCH = {'state', 'schema', 'test_synthetic', 'report'}
PARENT = {'preflight', 'test_synthetic', 'schema', 'prepare', 'prepared', 'evaluations',
          'linux_hosts', 'report', 'cleanup', 'output'}
REASONS = {'exit', 'signal', 'stderr', 'timeout', 'launch', 'io', 'invalid', 'unknown'}


def allowed(scope, target, op, reason, trace):
    if scope == 'evaluations' and target == '-' and op == 'test_synthetic' and trace == '-':
        return reason in REASONS or reason in {name.replace(' ', '-') for name in SCHEMA_ERRORS.values()}
    if reason not in REASONS or trace not in ('-', 'valid', 'invalid'):
        return False
    if trace != '-' and (op not in ISOLATED or reason in {'launch', 'timeout'}):
        return False
    if trace == '-' and op in ISOLATED and reason in {'exit', 'signal', 'stderr'}:
        return False
    if scope == 'devdsk':
        return target in TARGETS and op in SHARED
    if scope == 'evaluations':
        return (target == '-' and op in BATCH) or (target in TARGETS and op in SHARED | VIEWS)
    if scope == 'linux_hosts':
        return target == 'stonebark-hosts' and op in SHARED | HOSTS
    if scope == 'prepare':
        return target == '-' and op in PREP
    return False


def record(error):
    fields = error.target, error.operation, error.reason, error.trace
    if (fields[0] == '-' and fields[1] in PARENT and fields[2] in REASONS and fields[3] == '-' or
            any(allowed(scope, *fields) for scope in ('evaluations', 'linux_hosts', 'prepare'))):
        return 'M1D1 ' + ' '.join(fields)
    return 'M1D1 - unknown unknown -'


def abort(error):
    # Direct local CLIs retain their existing human-readable errors.
    if os.environ.get('M1_CHILD') != '1':
        sys.exit(str(error))
    sys.exit(record(detail(error)))


def decode(script, args, data):
    if len(data) > 96 or not data.isascii() or not data.endswith(b'\n'):
        return None
    fields = data[:-1].decode('ascii').split(' ')
    if len(fields) != 5 or fields[0] != 'M1D1' or not allowed(script, *fields[1:]):
        return None
    _, target, operation, reason, trace = fields
    if script == 'devdsk' and (len(args) != 2 or args[1] != target):
        return None
    failure = Failure('child failed', reason=reason, trace=trace)
    failure.operation, failure.target = operation, target
    return failure
