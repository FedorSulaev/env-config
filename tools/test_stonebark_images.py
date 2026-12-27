"""Synthetic records only. Run from the checkout root."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


DECLARED = {
    'actualBudget': 'docker.io/actualbudget/actual-server@sha256:85fa37b0cd2f5730ad2554210557f31fc650463c415c7bf95303944ed711f7bb',
    'nextcloud-db': 'docker.io/library/postgres@sha256:5a6fcbc5d93831991d2386fa634509b3c49a1ac5ffb70c13c2322840f821d7e7',
    'nextcloud-redis': 'docker.io/library/redis@sha256:b1addbe72465a718643cff9e60a58e6df1841e29d6d7d60c9a85d8d72f08d1a7',
    'nextcloud': 'docker.io/library/nextcloud@sha256:83198f8963964ecc32e373af91b18f3b19600c51afd9d3ec908d52099c22def8',
}


def digest(n):
    return f'sha256:{n:064x}'


def records():
    rows = {}
    for i, (name, ref) in enumerate(DECLARED.items(), 1):
        image = dict(platform='linux/amd64', manifest=ref, index=digest(i+10), config=digest(i+20))
        rows[name] = dict(declared=ref, image_id=image['config'], current=image, candidate=image.copy(),
                          rollback=dict(manifest=ref, independently_available=True))
    return rows


class Images(unittest.TestCase):
    def check(self, data=None, code=1, cwd=None):
        result = subprocess.run([sys.executable, '-I', '-B', Path('tools/stonebark_images.py').absolute(),
                                 *([] if data is None else ['-'])],
                                input=data or '', capture_output=True, text=True, timeout=5, cwd=cwd)
        if code == 2:
            self.assertEqual((result.returncode, result.stdout, result.stderr),
                             (2, '', 'invalid declarations or evidence\n'))
            return
        self.assertEqual((result.returncode, result.stderr), (code, ''))
        return json.loads(result.stdout)

    def test_no_evidence(self):
        report = self.check()
        self.assertEqual(report['scope'], 'reported only; not live verification')
        self.assertEqual({k: row['declared'] for k, row in report['services'].items()}, DECLARED)
        for row in report['services'].values():
            self.assertEqual(row['status'], 'missing evidence')
            self.assertEqual(row['platform'], 'linux/amd64')
            for key in ('image_id', 'current', 'candidate', 'rollback'):
                self.assertIsNone(row[key])

    def test_platform_pins_and_upgrade(self):
        rows = records()
        report = self.check(json.dumps(rows), 0)['services']
        for name, row in rows.items():
            self.assertEqual(report[name], dict(row, platform='linux/amd64', status='same-byte pin'))
        new = rows['nextcloud']['candidate']
        new['index'] = digest(51)
        self.assertEqual(self.check(json.dumps(rows), 0)['services']['nextcloud']['status'], 'same-byte pin')
        new['manifest'] = 'docker.io/library/nextcloud@' + digest(50)
        self.assertEqual(self.check(json.dumps(rows))['services']['nextcloud']['status'], 'upgrade')

    def test_incomplete_or_inconsistent(self):
        old = records()['nextcloud']['current']
        ref = 'docker.io/library/nextcloud@'
        for field, value in [
            ('declared', DECLARED['nextcloud-db']), ('image_id', digest(100)),
            ('current.platform', 'linux/arm64'), ('candidate.platform', None),
            ('current.index', 'sha256:abc'), ('candidate.index', old['config']),
            ('candidate.config', digest(100)), ('current.config', digest(100)),
            ('candidate.manifest', ref + digest(100)),  # unchanged index
            ('candidate.manifest', ref + old['index']), ('current.manifest', ref + old['config']),
            ('candidate.manifest', 'docker.io/library/nextcloud:35'),
            ('candidate.manifest', 'docker.io/library/redis@' + digest(4)),
            ('rollback.manifest', ref + digest(100)), ('rollback.independently_available', 1),
            ('rollback.independently_available', False), ('rollback', None), ('extra', True),
        ]:
            with self.subTest(field=field, value=value):
                rows = records()
                target = rows['nextcloud']
                *path, key = field.split('.')
                for part in path:
                    target = target[part]
                target[key] = value
                status = self.check(json.dumps(rows))['services']['nextcloud']['status']
                self.assertIn('invalid', status)
        rows = records()
        del rows['actualBudget'], rows['nextcloud']['current']['index']
        report = self.check(json.dumps(rows))['services']
        self.assertEqual(report['actualBudget']['status'], 'missing evidence')
        self.assertIn('missing current.index', report['nextcloud']['status'])

    def test_ambiguous_documents(self):
        data = json.dumps(records())
        for bad in (data.replace('"index":', '"index": null, "index":'),
                    '{"nextcloud":null,' + data[1:], '{"extra":null,' + data[1:],
                    '[]', '', data + data):
            self.check(bad, 2)

    def test_digest_reused_between_services(self):
        rows = records()
        rows['actualBudget']['candidate']['index'] = rows['nextcloud']['current']['index']
        self.check(json.dumps(rows), 2)

    def test_invalid_record_does_not_taint_other_rows(self):
        rows = records()
        rows['actualBudget']['current']['config'] = rows['nextcloud']['current']['index']
        report = self.check(json.dumps(rows))['services']
        self.assertIn('invalid', report['actualBudget']['status'])
        self.assertEqual(report['nextcloud']['status'], 'same-byte pin')

    def test_inactive_declarations(self):
        source = Path('hosts/stonebark/stonebark.nix')
        text = source.read_text()
        start = text.index('      nextcloud-redis = {\n')
        end = text.index('\n\n      nextcloud = {', start)
        data = json.dumps(records())
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / source
            target.parent.mkdir(parents=True)
            target.write_text(text)
            self.check(data, 0, root)
            for case, changed in {
                'removed': text[:start] + text[end:],
                'commented': text[:start] + '    /*\n' + text[start:end] + '\n    */' + text[end:],
                'wrong parent': text.replace('  virtualisation = {', '  alternate = {'),
            }.items():
                with self.subTest(case=case):
                    target.write_text(changed)
                    self.check(data, 2, root)

    def test_current_must_match_pin(self):
        rows = records()
        row = rows['nextcloud']
        for field in ('current', 'candidate', 'rollback'):
            row[field]['manifest'] = 'docker.io/library/nextcloud@' + digest(50)
        self.assertIn('invalid', self.check(json.dumps(rows))['services']['nextcloud']['status'])

    def test_declaration_drift(self):
        source = Path('hosts/stonebark/stonebark.nix')
        text = source.read_text()
        for name, ref in DECLARED.items():
            self.assertIn(f'{name} = {{\n        image = "{ref}";', text)
        pin = DECLARED['nextcloud']
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / source
            target.parent.mkdir(parents=True)
            target.write_text(text.replace(pin, 'docker.io/library/nextcloud:35'))
            self.check(json.dumps(records()), 2, root)
            target.write_text(text.replace(pin, pin + '"; image = "other'))
            self.check(json.dumps(records()), 2, root)


if __name__ == '__main__':
    unittest.main()
