"""M1 entry point. Run only through the trusted tools/run environment."""
import os
import sys

from m1_common import Failure, emit, require
import m1_static


def check(mode, cache):
    if mode in ('evaluation', 'linux-integration', 'check'):
        import m1_systems
        return m1_systems.check(mode, cache)
    return m1_static.check(mode)


def recipe(mode, cache='off'):
    # Only normal completion may acknowledge the recipe on its private pipe.
    os.set_inheritable(4, False)
    os.umask(0o077)
    try:
        require(sys.executable.startswith('/nix/store/') and sys.flags.isolated,
                'use ./tools/run with the pinned Python')
        require(check(mode, cache) == mode, f'incomplete M1 check: {mode}')
        emit(mode, 4)
    except (Failure, OSError, ValueError) as error:
        emit(f'M1 failed: {error}\n', 2)
        sys.exit(1)


if __name__ == '__main__':
    sys.exit('Use ./tools/run just parse fmt-check lint')
