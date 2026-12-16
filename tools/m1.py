"""M1 entry point. Run only through the trusted tools/run environment."""
import os
import sys
from pathlib import Path

# -I excludes user site, PYTHONPATH and cwd. Only add the reviewed tool directory.
tools = Path(__file__).absolute().parent
sys.path.insert(0, str(tools))
from m1_common import Failure, emit, require


def main(name, *args):
    os.umask(0o077)
    require(sys.executable.startswith('/nix/store/') and sys.flags.isolated,
            'use ./tools/run with the pinned Python', 2)
    require(name == 'static', f'Unknown check group: {name}', 2)
    import m1_static
    return m1_static.check(args)


def recipe(name, mode):
    # Do not let a silent launcher, an implicit None, or SystemExit(0)
    # acknowledge a recipe. The shell checks both exit and the private pipe.
    os.set_inheritable(4, False)
    try:
        require(main(name, mode) == mode, f'incomplete M1 check: {mode}')
        emit(mode, 4)
    except Failure as error:
        if str(error):
            emit(str(error) + '\n', 2)
        sys.exit(error.code)
    except (OSError, ValueError, KeyError, TypeError) as error:
        emit(f'M1 failed: {error}\n', 2)
        sys.exit(1)


if __name__ == '__main__':
    sys.exit('Use ./tools/run just parse fmt-check lint')
