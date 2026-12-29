#!/usr/bin/env python3
"""Offline Stonebark image matrix. From the trusted root with warm pinned tools:

    ./tools/run python3 -I -B tools/stonebark_images.py
    ./tools/run python3 -I -B tools/stonebark_images.py - < synthetic.json
    ./tools/run python3 -I -B tools/test_stonebark_images.py

No arguments: all evidence missing. '-' reads one synthetic JSON object keyed
by service (see records() in the test). Each reported index selects one
linux/amd64 repository@manifest, which points to a config. The old image ID
must match that config and the current manifest must match the declared pin.
Rollback means independent availability of that old
manifest and its contents, not a local cache or a fresh tag lookup.

Exit 0 only for four consistent direct platform pins (index changes alone
don't change those bytes). Exit 1 for missing/invalid rows or any changed
manifest: review as an upgrade even with identical config. Exit 2 rejects
ambiguous input or declaration drift. No host, registry, artifact, retention
or recovery verification; never a rollout decision. Any change to the host
module requires rechecking the four declarations before updating its hash.
"""
import hashlib
import json
from pathlib import Path
import re
import sys


PLATFORM = 'linux/amd64'
# Recheck all four container image declarations before refreshing this module hash.
MODULE_SHA256 = '0b77cbf494629d33ac9d7d8b0c1c3a66db28e09201a8f65d87e895ea33c4e70d'
DECLARED = {
    'actualBudget': 'docker.io/actualbudget/actual-server@sha256:85fa37b0cd2f5730ad2554210557f31fc650463c415c7bf95303944ed711f7bb',
    'nextcloud-db': 'docker.io/library/postgres@sha256:5a6fcbc5d93831991d2386fa634509b3c49a1ac5ffb70c13c2322840f821d7e7',
    'nextcloud-redis': 'docker.io/library/redis@sha256:b1addbe72465a718643cff9e60a58e6df1841e29d6d7d60c9a85d8d72f08d1a7',
    'nextcloud': 'docker.io/library/nextcloud@sha256:83198f8963964ecc32e373af91b18f3b19600c51afd9d3ec908d52099c22def8',
}


def check_declarations():
    # Match the entire module: identical image lines can be inactive or reparented.
    path = Path('hosts/stonebark/stonebark.nix')
    if path.is_symlink() or not path.is_file():
        raise ValueError
    if hashlib.sha256(path.read_bytes()).hexdigest() != MODULE_SHA256:
        raise ValueError


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def fields(obj, names, prefix=''):
    if not isinstance(obj, dict):
        raise ValueError('invalid ' + (prefix.rstrip('.') or 'record'))
    for key in names.split():
        if key not in obj:
            raise ValueError('missing ' + prefix + key)
    if obj.keys() - set(names.split()):
        raise ValueError('invalid extra fields')


def classify(record, pin):
    bindings = {}
    fields(record, 'declared image_id current candidate rollback')
    if record['declared'] != pin:
        raise ValueError('invalid declaration')
    repo = pin.split('@')[0]
    for side in ('current', 'candidate'):
        image = record[side]
        fields(image, 'platform index manifest config', side + '.')
        if image['platform'] != PLATFORM:
            raise ValueError('invalid ' + side + '.platform')
        # A digest has one role and one reported child for this platform.
        child = None
        for role in ('config', 'manifest', 'index'):
            value = image[role]
            prefix = repo + '@' if role == 'manifest' else ''
            if not isinstance(value, str) or not re.fullmatch(re.escape(prefix) + 'sha256:[0-9a-f]{64}', value):
                raise ValueError(f'invalid {side}.{role}')
            digest = value.removeprefix(prefix)
            binding = (role, child)
            if bindings.setdefault(digest, binding) != binding:
                raise ValueError('invalid conflicting digest')
            child = digest
    old = record['current']
    if old['manifest'] != pin:
        raise ValueError('invalid current.manifest')
    if record['image_id'] != old['config']:
        raise ValueError('invalid image_id')
    rollback = record['rollback']
    fields(rollback, 'manifest independently_available', 'rollback.')
    if rollback['manifest'] != old['manifest'] or rollback['independently_available'] is not True:
        raise ValueError('invalid rollback evidence')
    same = old['manifest'] == record['candidate']['manifest']
    return ('same-byte pin' if same else 'upgrade'), bindings.keys()


def main():
    check_declarations()
    if sys.argv[1:] not in ([], ['-']):
        raise ValueError
    evidence = json.load(sys.stdin, object_pairs_hook=unique) if len(sys.argv) > 1 else {}
    if not isinstance(evidence, dict) or evidence.keys() - DECLARED.keys():
        raise ValueError
    rows = {name: dict(declared=pin, platform=PLATFORM, status='missing evidence',
                       image_id=None, current=None, candidate=None, rollback=None)
            for name, pin in DECLARED.items()}
    seen = set()
    for name, record in evidence.items():
        row = rows[name]
        try:
            status, digests = classify(record, row['declared'])
        except ValueError as error:
            row['status'] = str(error)
            continue
        if seen & digests:
            raise ValueError
        seen.update(digests)
        row.update(record, status=status)
    print(json.dumps(dict(scope='reported only; not live verification', services=rows), indent=2))
    return int(any(row['status'] != 'same-byte pin' for row in rows.values()))


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, RecursionError):
        print('invalid declarations or evidence', file=sys.stderr)
        sys.exit(2)
