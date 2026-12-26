"""Disconnected drills. From the trusted root: python3 -IB tools/test_stonebark_health.py"""

import contextlib
import io
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, 'tools')
import stonebark_health as health  # noqa: E402


class Drills(unittest.TestCase):
    def setUp(self):
        uid = patch('os.geteuid', return_value=1000)
        self.uid = uid.start()
        self.addCleanup(uid.stop)
        # Never pass a probe through to a real executable.
        mock = patch.object(subprocess, 'run', autospec=True)
        self.run = mock.start()
        self.addCleanup(mock.stop)

    def reply(self, body, code=0):
        self.run.return_value = subprocess.CompletedProcess([], code, body, b'CANARY')

    def test_explicit_opt_in_and_limits(self):
        for args in [[], ['--local', '11', '18081', '18082'], ['--local', '0', '1', '2'],
                     ['--local', '1', '9120', '123'], ['--local', '1', '80', '80'],
                     ['--local', '1', '80/CANARY', '42'], ['--local', '1', '65536', '42']]:
            self.assertEqual(health.main(args), 2)
        self.uid.return_value = 0
        self.reply(b'')
        self.assertEqual(health.main(['--local', '1', '18081', '18082']), 2)
        self.run.assert_not_called()

    def test_unsafe_root_evidence_on_passive_fallback(self):
        for root in [b'/ btrfs ro 100 80', b'/ tmpfs rw 100 80', b'/ btrfs rw 100 5']:
            for state in [b'', b'/ btrfs rw 100 50', root]:
                self.run.side_effect = [subprocess.CompletedProcess([], 0, line) for line in (state, root)]
                checks = health.sample(18081, 18082)
                results = [next(checks), next(checks)]
                self.assertEqual([key for key, value in results if value == 'unsafe'], ['state'])
                self.assertIn(('passive', 'bad'), results)

    def test_foreground_redacted_transitions(self):
        urls, units = set(), set()

        def fake(cmd, **kwargs):
            self.assertEqual(kwargs, dict(stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, timeout=5, env={'LC_ALL': 'C'}))
            self.assertTrue(cmd[0].startswith('/run/current-system/sw/bin/'))
            n = sleep.call_count
            if cmd[0].endswith('/findmnt'):
                if cmd[-1] == '/var/lib':
                    body = b'/ btrfs ro 100 50' if n < 2 else b'/ btrfs rw 100 50'
                else:
                    body = b'/srv/storage btrfs rw 100 50'
            elif cmd[0].endswith('/systemctl'):
                self.assertIn('show', cmd)
                units.add(cmd[-1])
                body = b'failed' if cmd[-1] == 'podman-nextcloud-db.service' and n < 4 else b'active'
            else:
                self.assertTrue(cmd[0].endswith('/curl'))
                web = cmd[-1].endswith('/')
                self.assertEqual(cmd[1:-1], [
                    '-q', '--silent', '--noproxy', '*', '--proto', '=http', '--max-time', '4',
                    '--max-filesize', '262144' if web else '16384',
                    *(['--output', '/dev/null'] if web else []),
                    '--write-out', '%{header_json}\n%{http_code}' if web else '\n%{http_code}',
                ])
                urls.add(cmd[-1])
                if cmd[-1].endswith('/health'):
                    body = b'CANARY.invalid/private\n500' if n < 3 else b'{"status":"UP","detail":"CANARY"}\n200'
                elif cmd[-1].endswith('/status.php'):
                    body = b'{"installed":true,"maintenance":false,"needsDbUpgrade":false}\n200'
                else:
                    body = b'{"location":["/login?next=%2F"],"set-cookie":["CANARY"]}\n302'
            return subprocess.CompletedProcess(cmd, 0, body, b'CANARY')

        self.run.side_effect = fake
        out = io.StringIO()
        with patch('time.sleep') as sleep, contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(health.main(['--local', '6', '18081', '18082']), 1)
        self.assertEqual(sleep.call_count, 5)
        self.assertEqual(self.run.call_count, 6 * 11)
        self.assertEqual(urls, {'http://127.0.0.1:18081/health', 'http://127.0.0.1:18082/status.php',
                                'http://127.0.0.1:9120/'})
        self.assertEqual(units, {name + '.service' for name in ('nginx', 'hermes-agent', 'podman-actualBudget',
                                 'podman-nextcloud', 'podman-nextcloud-db', 'podman-nextcloud-redis')})
        self.assertEqual(out.getvalue().splitlines(), ['1 state unsafe', '3 db-unit open', '3 budget open',
                         '4 state signal-cleared', '5 budget recovered', '6 db-unit recovered',
                         'final owner-review-required'])

    def test_final_reports_pending_and_unresolved_loss(self):
        for series, code, summary in [('bad bad', 1, 'db-unit'), ('bad bad bad ok', 1, 'db-unit'),
                                      ('bad bad bad ok ok', 0, 'clear'), ('unknown', 1, 'db-unit')]:
            samples = [[('db-unit', result)] for result in series.split()]
            out = io.StringIO()
            with patch.object(health, 'sample', side_effect=samples), patch('time.sleep'), contextlib.redirect_stdout(out):
                self.assertEqual(health.main(['--local', str(len(samples)), '1', '2']), code)
            self.assertEqual(out.getvalue().splitlines()[-1], 'final ' + summary)

    def test_activity_is_not_readiness(self):
        for state, expected in [(b'active', 'ok'), (b'inactive', 'bad'), (b'failed', 'bad'),
                                (b'activating', 'bad'), (b'CANARY', 'unknown')]:
            self.reply(state + b'\n')
            self.assertEqual(health.unit('nginx'), expected)
        self.reply(b'active', 1)
        self.assertEqual(health.unit('nginx'), 'unknown')

    def test_nextcloud_status_not_just_http_success(self):
        ready = b'{"installed":true,"maintenance":false,"needsDbUpgrade":false}'
        self.reply(ready + b'\n200')
        self.assertEqual(health.application('files', 18082), 'ok')
        for body in [ready.replace(b'false', b'true', 1), ready.replace(b'Upgrade":false', b'Upgrade":true'),
                     ready.replace(b'true', b'1'), b'{}', b'CANARY', b'[' * 5000,
                     b'{"installed":false,' + ready[1:], b'{"extra":NaN,' + ready[1:]]:
            self.reply(body + b'\n200')
            self.assertEqual(health.application('files', 18082), 'bad')

    def test_backend_contracts(self):
        up = b'{"status":"UP"}'
        for body, code, expected in [(up + b'\n200', 0, 'ok'), (b'<html>\n200', 0, 'bad'),
                                     (b'{"status":"DOWN"}\n200', 0, 'bad'),
                                     (up + b'\n302', 0, 'bad'), (b'\n503', 0, 'bad'),
                                     (b'\n403', 0, 'unknown'), (b'', 7, 'bad'), (b'', 28, 'bad'),
                                     (b'', 63, 'bad'), (b'', 2, 'unknown')]:
            self.reply(body, code)
            self.assertEqual(health.application('budget', 18081), expected)

    def test_only_expected_local_sign_in_redirect(self):
        headers = b'{"location":["/login?next=%2F"]}'
        for status, expected in [(b'302', 'ok'), (b'301', 'bad'), (b'200', 'bad'),
                                 (b'401', 'unknown'), (b'403', 'unknown'), (b'500', 'bad')]:
            self.reply(headers + b'\n' + status)
            self.assertEqual(health.application('web', 9120), expected)

    def test_reject_ambiguous_or_malformed_redirects(self):
        for headers in [
            b'{"location":["/login?next=%2F","//other.invalid"]}',
            b'{"location":["/login?next=%2F","/login?next=%2F"]}',
            b'{"location":["/other"],"location":["/login?next=%2F"]}',
            b'{"location":["/login?next=%2F"],"Location":["/other"]}',
            b'{"location":["/login?next=%2F"],"location\\u0000":["/other"]}',
            b'{"location":["/login?next=%2F"],"x-test":["a\\r\\nLocation: /other"]}',
            b'{"location":["/login?next=%2F"],"x-test":NaN}',
            b'{"location":["/login?next=%2F\\t"]}',
            b'{"location":["//other.invalid/login?next=%2F"]}',
            b'{"location":["/login?next=%2F%2Fother.invalid"]}',
            b'{"location":"/login?next=%2F"}', b'{"location":[]}',
            b'{}', b'[]', b'', b'/login?next=%2F',
        ]:
            with self.subTest(headers=headers):
                self.reply(headers + b'\n302')
                self.assertEqual(health.application('web', 9120), 'bad')

    def test_restricted_observer_distinguishes_backing_filesystem(self):
        attrs = {'TARGET': '/', 'FSTYPE': 'btrfs', 'OPTIONS': 'ro,noatime', 'VFS-OPTIONS': 'ro',
                 'FS-OPTIONS': 'rw,space_cache=v2', 'SIZE': '100', 'AVAIL': '60'}

        def findmnt(cmd, **kwargs):
            columns = cmd[cmd.index('-o') + 1].split(',')
            return subprocess.CompletedProcess(cmd, 0, ' '.join(attrs[k] for k in columns).encode())

        self.run.side_effect = findmnt
        self.assertEqual(health.storage('/var/lib'), 'ok')
        attrs['FS-OPTIONS'] = 'ro,space_cache=v2'
        self.assertEqual(health.storage('/var/lib'), 'unsafe')
        attrs['FS-OPTIONS'] = 'space_cache=v2'
        self.assertEqual(health.storage('/var/lib'), 'unknown')

    def test_storage(self):
        for line, expected in [
            (b'/ btrfs rw,noatime 100 16', 'ok'),
            (b'/ btrfs rw 100 15', 'bad'),
            (b'/ btrfs rw 100 5', 'unsafe'),
            (b'/ btrfs ro,noatime 100 90', 'unsafe'),
            (b'/ btrfs ro', 'unsafe'),
            (b'/var/lib btrfs rw 100 50', 'unsafe'),
            (b'/ tmpfs rw 100 50', 'unsafe'),
            (b'/ btrfs rw 0 0', 'unknown'),
            (b'/ btrfs rw 10 11', 'unknown'),
            (b'/ btrfs rw 10_0 90', 'unknown'),
            (b'', 'unknown'),
        ]:
            self.reply(line)
            self.assertEqual(health.storage('/var/lib'), expected, line)
        self.reply(b'/ btrfs rw 100 90')
        self.assertEqual(health.storage('/srv/storage'), 'bad')  # passive, not in use
        self.reply(b'/srv/storage btrfs rw 100 90')
        self.assertEqual(health.storage('/srv/storage'), 'ok')

    def test_observer_error_is_not_evidence_of_loss(self):
        for error in (PermissionError('CANARY'), subprocess.TimeoutExpired('CANARY', 5)):
            self.run.side_effect = error
            self.assertEqual(health.storage('/'), 'unknown')

    def events(self, series):
        incident = health.Incident()
        return [(n, event) for n, result in enumerate(series.split(), 1)
                if (event := incident.update(result))]

    def test_unsafe_is_immediate_and_stays_escalated(self):
        self.assertEqual(self.events('unsafe unsafe bad bad bad ok ok'),
                         [(1, 'unsafe'), (7, 'signal-cleared')])
        self.assertEqual(self.events('bad bad bad unsafe unsafe'), [(3, 'open'), (4, 'unsafe')])

    def test_unknown_interrupts_both_streaks_without_resolving(self):
        self.assertEqual(self.events('bad bad unknown bad bad bad ok unknown ok ok'),
                         [(3, 'unknown'), (6, 'open'), (8, 'unknown'), (10, 'recovered')])
        self.assertEqual(self.events('unknown unknown ok'), [(1, 'unknown')])

    def test_loss_flap_recovery_and_recurrence(self):
        self.assertEqual(self.events('bad bad ok bad bad bad bad ok bad ok ok ok bad bad bad'),
                         [(6, 'open'), (11, 'recovered'), (15, 'open')])


if __name__ == '__main__':
    unittest.main()
