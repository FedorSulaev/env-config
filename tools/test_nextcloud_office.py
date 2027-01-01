"""Run the rendered Office oneshot against a fake Podman, never a live container."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


MODULE = 'hosts/stonebark/nextcloud-office.nix'
STUBS = r'''
flock() { :; }
jq() { read -r line && [[ $line == ready ]]; }
sleep() { echo "sleep $1" >>events; CURRENT=$AFTER_WAIT; }
podman() {
  while [[ $# -gt 0 && $1 != occ ]]; do shift; done
  shift || return 127
  case $1 in
    status) echo ready ;;
    config:app:get) echo "$CURRENT" ;;
    app:enable) echo enable >>events ;;
    app:getpath) echo /var/www/html/custom_apps/richdocumentscode ;;
    richdocuments:activate-config)
      [[ $2 == "--wopi-url=$NEXTCLOUD_URL/custom_apps/richdocumentscode/proxy.php?req=" ]] || return 126
      echo activate >>events
      read -r rc <&8 || return 127
      if [[ " $* " == *' --quiet '* ]]; then return "$rc"; fi
      echo 'private-output'
      echo "$MESSAGE https://private.invalid" >&2
      return "$rc" ;;
    *) return 127 ;;
  esac
}
exec 8<results
'''


class Office(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        expression = f'(import ./{MODULE} {{config={{}}; pkgs={{}};}}).systemd.services.nextcloud-office.script'
        script = json.loads(subprocess.check_output([
            'nix-instantiate', '--eval', '--strict', '--json', '--store', 'dummy://',
            '--restrict-eval', '-I', MODULE, '-E', expression,
        ]))
        cls.script = script.replace('/var/lib/nextcloud', '.').replace(
            '/run/stonebark-nextcloud-cron.inflight', './inflight')

    def simulate(self, results, current='', message='Failed to fetch discovery endpoint from', after_wait=''):
        with tempfile.TemporaryDirectory() as tmp:
            events = Path(tmp, 'events')
            events.touch()
            Path(tmp, 'results').write_text(''.join(f'{rc}\n' for rc in results))
            run = subprocess.run([shutil.which('bash'), '-c', STUBS + self.script],
                                 env={'PATH': '/nonexistent', 'NEXTCLOUD_URL': 'https://files.invalid',
                                      'CURRENT': current, 'MESSAGE': message, 'AFTER_WAIT': after_wait},
                                 cwd=tmp, timeout=5, capture_output=True, text=True)
            self.assertNotIn('private', run.stdout + run.stderr)
            return run, events.read_text().splitlines()

    def test_delayed_activation_only_retries_final_step(self):
        run, events = self.simulate([1, 1, 0], after_wait='https://files.invalid/custom_apps/richdocumentscode/proxy.php?req=')
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(events, ['enable', 'activate', 'sleep 10', 'activate', 'sleep 10', 'activate'])
        self.assertIn('3/10', run.stderr)

    def test_persistent_failure_stops_without_final_sleep(self):
        run, events = self.simulate([1] * 10 + [0])
        self.assertEqual(run.returncode, 1)
        self.assertEqual(events, ['enable'] + ['activate', 'sleep 10'] * 9 + ['activate'])
        self.assertIn('discovery', run.stderr)
        self.assertIn('10/10', run.stderr)
        self.assertIn('HTTPS', run.stderr)

    def test_other_failure_messages_are_classified_not_forwarded(self):
        for message, reason in [('Failed to fetch capabilities endpoint', 'capabilities'),
                                ('Failed to determine public URL', 'public URL'),
                                ('unknown failure', 'activation')]:
            with self.subTest(message=message):
                run, _ = self.simulate([1, 0], message=message)
                self.assertEqual(run.returncode, 0)
                self.assertIn(reason, run.stderr)

    def test_podman_error_is_not_retried(self):
        run, events = self.simulate([125, 0])
        self.assertEqual(run.returncode, 125)
        self.assertEqual(events, ['enable', 'activate'])
        self.assertIn('125', run.stderr)

    def test_immediate_success(self):
        run, events = self.simulate([0])
        self.assertEqual(run.returncode, 0)
        self.assertEqual(events, ['enable', 'activate'])

    def test_external_server_is_not_replaced(self):
        run, events = self.simulate([0], current='https://other.invalid')
        self.assertNotEqual(run.returncode, 0)
        self.assertIn('Another Office server', run.stderr)
        self.assertEqual(events, [])

    def test_external_server_selected_during_wait_stops_retry(self):
        run, events = self.simulate([1, 0], after_wait='https://other.invalid')
        self.assertNotEqual(run.returncode, 0)
        self.assertIn('Another Office server', run.stderr)
        self.assertEqual(events, ['enable', 'activate', 'sleep 10'])


if __name__ == '__main__':
    unittest.main()
