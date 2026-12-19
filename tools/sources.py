"""Project reviewed public source metadata without resolving any inputs."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).absolute().parent))
from m1_common import Failure, emit, regular, require, run_process


KEYS = ('nixpkgs_4 flake-parts nixpkgs-lib home-manager_2 nix-darwin disko NixVirt '
        'hardware sops-nix hermes-agent flake-parts_2 home-manager nixpkgs_3 '
        'pyproject-build-systems pyproject-nix uv2nix').split()
LOCK = '865a93d21cac6514c94485f47409ffe70be5adb59a00c583f68407b5c97b9a13'
GRAPH = '0f45eddf61db55c1bb17be52a2cdbe5fd83d9961a2a2000c3dbc0a9a477d08eb'


def fixed_path(tool, home, nar):
    require(re.fullmatch(r'sha256-[A-Za-z0-9+/]{43}=', nar), 'invalid public hash')
    result = run_process(tool, '--store', 'dummy://', '--print-fixed-path', '--recursive',
                         'sha256', nar, 'source', env=dict(HOME=home, NIX_CONF_DIR=home))
    require(result.returncode == 0 and not result.stderr and
            re.fullmatch(rb'/nix/store/[a-z0-9]{32}-source\n', result.stdout), 'invalid fixed path')
    return result.stdout[:-1].decode('ascii')


def project():
    try:
        regular('flake.lock')
        raw = Path('flake.lock').read_bytes()
    except (OSError, Failure):
        raise Failure('expected a direct regular flake.lock') from None
    require(hashlib.sha256(raw).hexdigest() == LOCK, 'unreviewed flake.lock')
    nodes = json.loads(raw)['nodes']
    tool = shutil.which('nix-store')
    require(tool and tool.startswith('/nix/store/'), 'expected pinned nix-store')
    public = {}
    with tempfile.TemporaryDirectory() as home:
        for key in KEYS:
            item = nodes[key]
            pin = item['locked']
            nar = pin['narHash']
            path = fixed_path(tool, home, nar)
            # The pinned FlakeHub NixVirt tree has a GitHub mirror (same NAR).
            if key == 'NixVirt':
                repo = 'AshleyYakeley/NixVirt'
            else:
                require(pin['type'] == 'github', 'unexpected public source')
                repo = pin['owner'] + '/' + pin['repo']
            stamp = datetime.fromtimestamp(pin['lastModified'], timezone.utc)
            public[key] = dict(inputs=item.get('inputs', {}), path=path, narHash=nar, rev=pin['rev'],
                               lastModified=pin['lastModified'], lastModifiedDate=stamp.strftime('%Y%m%d%H%M%S'),
                               repo=repo)
    root = {k: v for k, v in nodes['root']['inputs'].items() if v in public}
    data = (json.dumps(dict(nodes=public, root=root), indent=2) + '\n').encode()
    require(hashlib.sha256(data).hexdigest() == GRAPH, 'unexpected public graph')
    return data


if __name__ == '__main__':
    try:
        require(len(sys.argv) == 1, 'expected no arguments')
        emit(project())
    except Failure as error:
        sys.exit(str(error))
