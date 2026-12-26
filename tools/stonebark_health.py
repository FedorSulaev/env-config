"""Foreground Stonebark observations, not a service, notifier or repair tool.

Disconnected drills from a trusted checkout: python3 -IB tools/test_stonebark_health.py
Only after separate approval and verification of the local ports and contracts:
    python3 -IB tools/stonebark_health.py --local SAMPLES ACTUAL_PORT NEXTCLOUD_PORT

Use an ordinary account with systemctl, findmnt and curl >=8.4 in the NixOS
system profile. Supply only the confirmed loopback ports, not URLs or secrets.
HTTP GETs may generate server logs. Do not retain or forward results. No daemon,
private input lookup, inherited proxy settings, redirects or state between runs.

1-10 sequential rounds, nominally 60 s apart; 5 s per command (not a hard
deadline for a blocked kernel). Per check: open once on the third consecutive
failure; recover on two consecutive good samples. Unknown breaks both streaks,
never resolves loss. Final line lists outstanding IDs including pending failures.
Exit 0 if clear, 1 if outstanding or any unsafe signal, 2 for invalid invocation.

Expect Btrfs on / backing /var/lib and a separate passive /srv/storage. Passive
fallback to / or <=15% available is ordinary loss. Unexpected mount/type,
read-only superblock or <=5% is immediately unsafe. Per-mount restrictions
and write access are not tested. Even after signal-cleared, require owner
review; never infer device identity, bind contents or metadata headroom.
Activity is not SQL/Redis readiness. Actual /health must report UP; Nextcloud
/status.php must report ready flags. Expect the exact anonymous Hermes sign-in
redirect without following it. Recheck contracts after upgrades. No proof of
sync, dispatch, proxy, TLS, public reachability, host uptime or recoverability.
"""

from dataclasses import dataclass
import json
import os
import re
import subprocess
import sys
import time


UNITS = {
    'proxy-unit': 'nginx', 'gateway-unit': 'hermes-agent', 'budget-unit': 'podman-actualBudget',
    'db-unit': 'podman-nextcloud-db', 'cache-unit': 'podman-nextcloud-redis',
    'files-unit': 'podman-nextcloud',
}


def probe(program, *args):
    try:
        result = subprocess.run(['/run/current-system/sw/bin/' + program, *args],
                                timeout=5, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env={'LC_ALL': 'C'})
        return result.returncode, result.stdout
    except (OSError, subprocess.TimeoutExpired):
        return None, b''


def unit(name):
    code, output = probe('systemctl', '--no-pager', '--no-ask-password', 'show',
                         '--property=ActiveState', '--value', name + '.service')
    if code != 0:
        return 'unknown'
    state = output.strip()
    if state in (b'failed', b'inactive', b'activating', b'deactivating', b'maintenance'):
        return 'bad'
    return 'ok' if state == b'active' else 'unknown'


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def reject_constant(_):
    raise ValueError


def sign_in_redirect(headers):
    # curl header_json uses lowercase field names and preserves repeated values.
    if not isinstance(headers, dict) or headers.get('location') != ['/login?next=%2F']:
        return False
    for field, values in headers.items():
        if not re.fullmatch(r"[a-z0-9!#$%&'*+.^_`|~-]+", field):
            return False
        if not isinstance(values, list) or not values:
            return False
        for value in values:
            if not isinstance(value, str) or re.search(r'[\x00-\x1f\x7f]', value):
                return False
    return True


def application(name, port):
    path = {'files': '/status.php', 'budget': '/health', 'web': '/'}[name]
    discard = ['--output', '/dev/null'] if name == 'web' else []
    report = '%{header_json}\n%{http_code}' if discard else '\n%{http_code}'
    code, output = probe('curl', '-q', '--silent', '--noproxy', '*', '--proto', '=http',
                         '--max-time', '4', '--max-filesize', '262144' if discard else '16384',
                         *discard, '--write-out', report, f'http://127.0.0.1:{port}{path}')
    if code != 0:
        return 'bad' if code in (7, 18, 28, 52, 56, 63) else 'unknown'
    body, separator, status = output.rpartition(b'\n')
    if status in (b'401', b'403'):
        return 'unknown'
    if not separator or status != (b'302' if name == 'web' else b'200'):
        return 'bad'
    try:
        obj = json.loads(body.decode(), object_pairs_hook=unique, parse_constant=reject_constant)
        if name == 'web':
            ready = sign_in_redirect(obj)
        elif name == 'files':
            ready = (obj['installed'] is True and obj['maintenance'] is False
                     and obj['needsDbUpgrade'] is False)
        else:
            ready = obj['status'] == 'UP'
    except (ValueError, KeyError, TypeError, RecursionError):
        return 'bad'
    return 'ok' if ready else 'bad'


def storage(path):
    # Merged OPTIONS can include ro from the observer's own mount namespace.
    code, output = probe('findmnt', '-rnb', '-o', 'TARGET,FSTYPE,FS-OPTIONS,SIZE,AVAIL', '-T', path)
    fields = output.split()
    if code != 0 or len(fields) < 3 or len(output.splitlines()) != 1:
        return 'unknown'
    target, fs, options = fields[:3]
    expected = b'/srv/storage' if path == '/srv/storage' else b'/'
    risk = filesystem(fs, options, fields[3:])
    if path == '/srv/storage' and target == b'/':
        return 'unsafe-root' if risk == 'unsafe' else 'bad'
    return risk if target == expected else 'unsafe'


def filesystem(fs, options, counters):
    flags = options.split(b',')
    if fs != b'btrfs' or b'ro' in flags:
        return 'unsafe'
    if b'rw' not in flags or len(counters) != 2 or not all(v.isdigit() for v in counters):
        return 'unknown'
    try:
        size, available = map(int, counters)
    except ValueError:
        return 'unknown'
    if size <= 0 or not 0 <= available <= size:
        return 'unknown'
    if available * 100 <= size * 5:
        return 'unsafe'
    return 'bad' if available * 100 <= size * 15 else 'ok'


@dataclass
class Incident:
    bad: int = 0
    good: int = 0
    severity: str = ''
    unknown: bool = False

    def update(self, result):
        self.bad = self.bad + 1 if result == 'bad' else 0
        self.good = self.good + 1 if result == 'ok' else 0
        was_unknown, self.unknown = self.unknown, result == 'unknown'
        if self.unknown and not was_unknown:
            return 'unknown'
        if result == 'unsafe' and self.severity != 'unsafe':
            self.severity = 'unsafe'
            return 'unsafe'
        if not self.severity and self.bad == 3:
            self.severity = 'loss'
            return 'open'
        if self.severity and self.good == 2:
            old, self.severity = self.severity, ''
            return 'signal-cleared' if old == 'unsafe' else 'recovered'


def sample(budget, files):
    # Report unsafe state immediately. A missing passive mount can give a
    # second view of root: preserve adverse evidence but count root only once.
    state = storage('/var/lib')
    if state == 'unsafe':
        yield 'state', state
    passive = storage('/srv/storage')
    if state != 'unsafe':
        yield 'state', 'unsafe' if passive == 'unsafe-root' else state
    yield 'passive', 'bad' if passive == 'unsafe-root' else passive
    for key, name in UNITS.items():
        yield key, unit(name)
    for key, port in [('budget', budget), ('files', files), ('web', 9120)]:
        yield key, application(key, port)


def main(args):
    if os.geteuid() == 0 or len(args) != 4 or args[0] != '--local' or not all(
        re.fullmatch('[1-9][0-9]{0,4}', arg) for arg in args[1:]
    ):
        return 2
    count, budget, files = map(int, args[1:])
    if count > 10 or max(budget, files) > 65535 or len({budget, files, 9120}) != 3:
        return 2

    incidents = {}
    review = False
    for n in range(1, count + 1):
        start = time.monotonic()
        outstanding = []
        for key, result in sample(budget, files):
            incident = incidents.setdefault(key, Incident())
            event = incident.update(result)
            if event:
                print(n, key, event, flush=True)
            review |= result == 'unsafe'
            if result != 'ok' or incident.severity:
                outstanding.append(key)
        if n < count:
            time.sleep(max(0, start + 60 - time.monotonic()))
    if review:
        outstanding.append('owner-review-required')
    print('final', ','.join(outstanding) or 'clear')
    return int(bool(outstanding))


if __name__ == '__main__':
    status = main(sys.argv[1:])
    if status == 2:
        print('requires unprivileged --local SAMPLES ACTUAL_PORT NEXTCLOUD_PORT', file=sys.stderr)
    sys.exit(status)
