"""Controls for offline synthetic evaluation. No network or real inputs."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, 'tools')
import devdsk as d
from diagnostics import detail, record


class DevDsk(unittest.TestCase):
    def test_paths_and_marker(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            with patch.dict(os.environ, TMPDIR=tmp):
                store = Path(tmp) / 'store'
                store.mkdir(mode=0o700)
                marker = store / '.fixture-store'
                marker.touch()
                db = store / 'nix/var/nix/db/db.sqlite'
                db.parent.mkdir(parents=True)
                db.write_bytes(b'fixture')
                (store / 'nix/store').mkdir()
                self.assertEqual(d.prepared(str(store)), store)
                link = store / 'other'
                link.hardlink_to(db)
                with self.assertRaises(d.Failure):
                    d.prepared(str(store))
                link.unlink()
                (Path(tmp) / 'link').symlink_to(store)
                for name in ('link', './store', 'store/../store', 'store/', 'store?x', 'store:'):
                    with self.subTest(name=name), self.assertRaises(d.Failure):
                        d.prepared(tmp + '/' + name)
                pending = store / '.fixture-store.pending'
                pending.touch()
                with self.assertRaises(d.Failure):
                    d.prepared(str(store))
                pending.unlink()
                (store / 'alias').hardlink_to(marker)
                with self.assertRaises(d.Failure):
                    d.prepared(str(store))

    def test_inventory(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            store = Path(tmp)
            public = store / 'nix/store/source'
            public.mkdir(parents=True)
            links = public.parent / '.links'
            links.mkdir()
            pins = {'/nix/store/source': 'hash'}
            d.inventory(store, pins)
            unknown = public.parent / 'unexpected'
            unknown.touch()
            with self.assertRaises(d.Failure):
                d.inventory(store, pins)
            unknown.unlink()
            public.rmdir()
            public.symlink_to(links)
            with self.assertRaises(d.Failure):
                d.inventory(store, pins)

    def test_record(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            store = Path(tmp)
            path = '/nix/store/' + '0' * 32 + '-home-manager-generation.drv'
            data = ('{"drvPath":"' + path + '","system":"x86_64-linux","target":"DevDsk"}\n').encode()
            drv = store / path[1:]
            drv.parent.mkdir(parents=True)
            with self.assertRaises(FileNotFoundError):
                d.record(store, data)
            drv.touch()
            with self.assertRaises(d.Failure):
                d.record(store, data)
            drv.write_bytes(b'local')
            self.assertEqual(d.record(store, data), data)
            (store / 'alias').hardlink_to(drv)
            with self.assertRaises(d.Failure):
                d.record(store, data)
            (store / 'alias').unlink()
            for bad in (b'', data[:-1], data * 2, data.replace(b'DevDsk', b'other'),
                        data.replace(b'x86_64', b'wrong'), data.replace(b'.drv', b'2.drv'),
                        data.replace(b'{', b'{"extra":1,'), data.replace(b'{', b'{"target":"DevDsk",')):
                with self.subTest(bad=bad), self.assertRaises((ValueError, d.Failure, OSError)):
                    d.record(store, bad)

    def test_stonebark_record(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            store = Path(tmp)
            path = '/nix/store/' + '0' * 32 + '-nixos-system-test-node-26.11.20261220.054708a.drv'
            data = ('{"drvPath":"' + path + '","system":"x86_64-linux","target":"stonebark"}\n').encode()
            drv = store / path[1:]
            drv.parent.mkdir(parents=True)
            with self.assertRaises(FileNotFoundError):
                d.record(store, data, 'stonebark')
            drv.touch()
            with self.assertRaises(d.Failure):
                d.record(store, data, 'stonebark')
            drv.write_bytes(b'local')
            self.assertEqual(d.record(store, data, 'stonebark'), data)
            with self.assertRaises(d.Failure):
                d.record(store, data)
            for bad in (data * 2, data[:-1], data.replace(b'stonebark', b'DevDsk'),
                        data.replace(b'x86_64', b'aarch64'), data.replace(b'test-node', b'other'),
                        data.replace(b'{', b'{"target":"stonebark",')):
                with self.subTest(bad=bad), self.assertRaises(d.Failure):
                    d.record(store, bad, 'stonebark')
            alias = store / 'alias'
            alias.hardlink_to(drv)
            with self.assertRaises(d.Failure):
                d.record(store, data, 'stonebark')
            drv.unlink()
            drv.symlink_to(alias)
            with self.assertRaises(d.Failure):
                d.record(store, data, 'stonebark')

    def test_hosts_record(self):
        target = 'stonebark-hosts'
        prefix = '/nix/store/' + '0' * 32 + '-'
        path = prefix + 'hosts.drv'
        data = (f'{{"drvPath":"{path}","getent":"{prefix}getent-glibc-2.44-79",'
                f'"output":"{prefix}hosts","stdenvNoCC":"{prefix}stdenv-linux-no-cc",'
                f'"system":"x86_64-linux","target":"{target}"}}\n').encode()
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            store = Path(tmp)
            drv = store / path[1:]
            drv.parent.mkdir(parents=True)
            with self.assertRaises(FileNotFoundError):
                d.record(store, data, target)
            drv.touch()
            with self.assertRaises(d.Failure):
                d.record(store, data, target)
            drv.write_bytes(b'local')
            self.assertEqual(d.record(store, data, target), data)
            for other in ('DevDsk', 'stonebark', 'iso', 'breezora'):
                with self.assertRaises(d.Failure):
                    d.record(store, data, other)
            for bad in (data * 2, data[:-1], data.replace(b'stonebark-hosts', b'stonebark'),
                        data.replace(b'x86_64-linux', b'aarch64-darwin'),
                        data.replace(b'hosts.drv', b'extra-hosts.drv'), data.replace(b'0-hosts"', b'0-hosts/bin"'),
                        data.replace(b'getent-glibc', b'other'), data.replace(b'-no-cc', b''),
                        data.replace(b'-no-cc', b'-no-cc.drv'), data.replace(b'2.44-79', b'2.44-79/bin'),
                        data.replace(b'0-getent', b'e-getent'), data.replace(b'0-stdenv', b'-stdenv'),
                        data.replace(b'"output"', b'"other"'), data.replace(b'{', b'{"output":"/extra",'),
                        data.replace(b'{', b'{"extra":"/extra",'),
                        data.replace(f'"getent":"{prefix}getent-glibc-2.44-79",'.encode(), b'')):
                with self.subTest(bad=bad), self.assertRaises(d.Failure):
                    d.record(store, bad, target)
            alias = store / 'alias'
            alias.hardlink_to(drv)
            with self.assertRaises(d.Failure):
                d.record(store, data, target)
            drv.unlink()
            drv.symlink_to(alias)
            with self.assertRaises(d.Failure):
                d.record(store, data, target)

    def test_iso_record(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            store = Path(tmp)
            path = '/nix/store/' + '0' * 32 + '-nixos-minimal-26.11.20261220.054708a-x86_64-linux.iso.drv'
            data = ('{"drvPath":"' + path + '","system":"x86_64-linux","target":"iso"}\n').encode()
            drv = store / path[1:]
            drv.parent.mkdir(parents=True)
            with self.assertRaises(FileNotFoundError):
                d.record(store, data, 'iso')
            drv.touch()
            with self.assertRaises(d.Failure):
                d.record(store, data, 'iso')
            drv.write_bytes(b'local')
            self.assertEqual(d.record(store, data, 'iso'), data)
            for bad in (data * 2, data[:-1], data.replace(b'"iso"', b'"stonebark"'),
                        data.replace(b'x86_64', b'aarch64'), data.replace(b'minimal', b'other'),
                        data.replace(b'{', b'{"target":"iso",')):
                with self.subTest(bad=bad), self.assertRaises(d.Failure):
                    d.record(store, bad, 'iso')
            (store / 'alias').hardlink_to(drv)
            with self.assertRaises(d.Failure):
                d.record(store, data, 'iso')

    def test_breezora_record(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            store = Path(tmp)
            path = '/nix/store/' + '0' * 32 + '-darwin-system-26.11.4748a9b.drv'
            data = ('{"drvPath":"' + path + '","system":"aarch64-darwin","target":"breezora"}\n').encode()
            drv = store / path[1:]
            drv.parent.mkdir(parents=True)
            with self.assertRaises(FileNotFoundError):
                d.record(store, data, 'breezora')
            drv.touch()
            with self.assertRaises(d.Failure):
                d.record(store, data, 'breezora')
            drv.write_bytes(b'local')
            self.assertEqual(d.record(store, data, 'breezora'), data)
            for bad in (data * 2, data[:-1], data.replace(b'breezora', b'iso'),
                        data.replace(b'aarch64-darwin', b'x86_64-linux'), data.replace(b'4748a9b', b'bad'),
                        data.replace(b'{', b'{"system":"aarch64-darwin",')):
                with self.subTest(bad=bad), self.assertRaises(d.Failure):
                    d.record(store, bad, 'breezora')
            for target, name in (('DevDsk', b'home-manager-generation'),
                                 ('stonebark', b'nixos-system-test-node-26.11.20261220.054708a'),
                                 ('iso', b'nixos-minimal-26.11.20261220.054708a-x86_64-linux.iso')):
                linux = data.replace(b'darwin-system-26.11.4748a9b', name)
                with self.assertRaises(d.Failure):
                    d.record(store, linux, 'breezora')
                with self.assertRaises(d.Failure):
                    d.record(store, linux.replace(b'breezora', target.encode()), target)
            alias = store / 'alias'
            alias.hardlink_to(drv)
            with self.assertRaises(d.Failure):
                d.record(store, data, 'breezora')
            drv.unlink()
            drv.symlink_to(alias)
            with self.assertRaises(d.Failure):
                d.record(store, data, 'breezora')

    def test_iso_warning(self):
        warning = d.ISO_WARNING
        self.assertIn(b"The user 'root' has multiple", warning)
        self.assertIn(b'users.users."root".hashedPassword: "!"', warning)
        result = subprocess.CompletedProcess([], 0, b'output', warning)
        self.assertEqual(d.positive(result, 'iso'), b'output')
        for target in ('DevDsk', 'stonebark', 'stonebark-hosts', 'breezora'):
            with self.assertRaises(d.Failure):
                d.positive(result, target)
        for bad in (b'', warning[:-1], warning * 2, warning + b'unrelated\n', b'unrelated\n' + warning,
                    warning.replace(b'root', b'other'), warning.replace(b'"!"', b'""'), b'\xff\n'):
            with self.subTest(bad=bad), self.assertRaises(d.Failure):
                d.positive(subprocess.CompletedProcess([], 0, b'output', bad), 'iso')
        with self.assertRaises(d.Failure):
            d.positive(subprocess.CompletedProcess([], 1, b'output', warning), 'iso')
        with self.assertRaises(d.Failure):
            d.rejected(subprocess.CompletedProcess([], 1, b'', warning), 'iso')

    def test_diagnostic(self):
        start = b'@nix {"action":"start","level":3,"id":1,"parent":0,"text":"work","type":0}\n'
        stop = b'@nix {"action":"stop","id":1}\n'
        error = (b'@nix {"action":"msg","level":0,"msg":"error","line":null,"column":null,"file":null,'
                 b'"raw_msg":"DevDsk: expected wrong-platform, got x86_64-linux"}\n')
        pair = start + stop
        result = subprocess.CompletedProcess([], 1, b'', pair + pair + error)
        self.assertTrue(d.rejected(result))
        tls = error.replace(b'DevDsk: expected wrong-platform, got x86_64-linux',
                            b'stonebark: expected forceSSL=false, got true')
        stone = subprocess.CompletedProcess([], 1, b'', pair + tls)
        self.assertTrue(d.rejected(stone, 'stonebark'))
        hosts = tls.replace(b'stonebark: expected forceSSL=false, got true',
                            b'stonebark-hosts: expected 192.0.2.21 budget.example.invalid, '
                            b'got 192.0.2.10 budget.example.invalid')
        self.assertTrue(d.rejected(subprocess.CompletedProcess([], 1, b'', pair + hosts), 'stonebark-hosts'))
        for bad in (tls, error, hosts * 2, hosts.replace(b'192.0.2.10', b'192.0.2.22'), hosts[:-1], start + hosts):
            with self.assertRaises(d.Failure):
                d.rejected(subprocess.CompletedProcess([], 1, b'', pair + bad), 'stonebark-hosts')
        compression = tls.replace(b'stonebark: expected forceSSL=false, got true',
                                  b'iso: expected zstd -Xcompression-level 4, got zstd -Xcompression-level 3')
        self.assertTrue(d.rejected(subprocess.CompletedProcess([], 1, b'', pair + compression), 'iso'))
        for bad in (tls, error, compression * 2, compression.replace(b'level 3', b'level 2')):
            with self.assertRaises(d.Failure):
                d.rejected(subprocess.CompletedProcess([], 1, b'', pair + bad), 'iso')
        with self.assertRaises(d.Failure):
            d.rejected(stone)
        with self.assertRaises(d.Failure):
            d.rejected(result, 'stonebark')
        for bad in (b'', pair, pair + error[:-1], start + error, stop + error, start + start + stop + error,
                    pair + error * 2, pair + error.replace(b'wrong-platform', b'other'),
                    error.replace(b'"level":0', b'"level":false'), error.replace(b'{', b'{"level":0,'),
                    error + b'unrelated failure\n'):
            with self.subTest(bad=bad), self.assertRaises((ValueError, d.Failure)):
                d.rejected(subprocess.CompletedProcess([], 1, b'', bad))
        for code, out in ((0, b''), (2, b''), (1, b'output')):
            with self.assertRaises(d.Failure):
                d.rejected(subprocess.CompletedProcess([], code, out, error))

    def test_breezora_unfilled(self):
        error = (b'@nix {"action":"msg","level":0,"msg":"error","line":null,"column":null,"file":null,'
                 b'"raw_msg":"The option `nix.buildMachines.\\"[definition 1-entry 1]\\".hostName\' was accessed '
                 b'but has no value defined. Try setting the option."}\n')

        def check(err, code=1, out=b''):
            return d.rejected(subprocess.CompletedProcess([], code, out, err), 'breezora')

        self.assertTrue(check(error))
        for bad in (b'', error[:-1], error * 2, error + d.ISO_WARNING, error + b'@nix {bad}\n',
                    error.replace(b'entry 1', b'entry 2'), error.replace(b'hostName', b'system'),
                    error.replace(b'"level":0', b'"level":false'), error.replace(b'{', b'{"level":0,')):
            with self.subTest(bad=bad), self.assertRaises((d.Failure, ValueError)):
                check(bad)
        for code, out in ((0, b''), (2, b''), (1, b'output')):
            with self.assertRaises(d.Failure):
                check(error, code, out)

    def test_snapshot(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            src = Path(tmp) / 'source'
            with patch.object(d, 'tracked', return_value=['flake.nix']), self.assertRaises(d.Failure):
                d.snapshot(src, b'{}')
            d.snapshot(src, b'{}')
            self.assertNotIn(b'inputs =', (src / 'flake.nix').read_bytes())
            self.assertFalse(list(src.rglob('*.lock')) + list(src.rglob('*.pub')))
            for name in d.FILES:
                self.assertEqual((src / name).read_bytes(), name.read_bytes())

    def test_target_snapshots(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            home, stone = Path(tmp) / 'home', Path(tmp) / 'stone'
            d.snapshot(home, b'{}')
            d.snapshot(stone, b'{}', 'stonebark')
            def names(root):
                return {str(p.relative_to(root)) for p in root.rglob('*') if p.is_file()}

            self.assertEqual(names(home) - names(stone), {
                'hosts/dev-dsk/dev-dsk-home-manager.nix',
                'hosts/common/home-manager/modules/tmux-module/tmux-dev-dsk.nix',
            })
            self.assertEqual(names(stone) - names(home), {
                'common/utility/host-spec.nix', 'hosts/common/disks/host-disk.nix',
                'hosts/common/home-manager/modules/alacritty-gnome.toml',
                'hosts/stonebark/stonebark.nix', 'hosts/stonebark/stonebark-home.nix',
                'hosts/stonebark/hermes.nix', 'hosts/stonebark/hardware-configuration.nix',
                'hosts/stonebark/libvirt/pools.nix', 'hosts/stonebark/gatus.nix',
                'hosts/stonebark/homebox.nix',
                'hosts/stonebark/nextcloud-cron.nix', 'hosts/stonebark/nextcloud_cron.py',
                'hosts/stonebark/nextcloud-office.nix',
                'hosts/stonebark/restic.nix', 'hosts/stonebark/restic.py', 'hosts/stonebark/restore.py',
                'hosts/stonebark/validation.nix', 'tools/packages.nix',
                'tests/synthetic/stonebark-services.nix', 'tests/synthetic/stonebark-hermes.nix',
            })
            self.assertNotIn(b'inputs =', (stone / 'flake.nix').read_bytes())
            self.assertFalse(list(stone.rglob('*.lock')) + list(stone.rglob('*.pub')))
            hosts = Path(tmp) / 'hosts'
            d.snapshot(hosts, b'{}', 'stonebark-hosts')
            self.assertEqual(names(hosts), names(stone))
            for name in names(stone):
                self.assertEqual((hosts / name).read_bytes(), (stone / name).read_bytes())
            for name in d.FILES:
                for target in ('stonebark', 'stonebark-hosts'):
                    with patch.object(d, 'tracked', return_value=sorted(set(d.tracked()) - {str(name)})), \
                            self.assertRaises(d.Failure):
                        d.snapshot(Path(tmp) / 'missing', b'{}', target)

    def check_stonebark(self, assertions):
        # Select only public declarations with the reviewed synthetic network.
        expression = '''
          let
            services = import <src/tests/synthetic/stonebark-services.nix>;
            inputs = (import <src/tests/synthetic/with-input.nix>) {} (i: i);
            module = networking: import <src/hosts/stonebark/stonebark.nix> {
              config.hostSpec.networking = networking;
              config.sops.secrets = {
                nextcloud_env.path = "/run/secrets/nextcloud_env";
                nextcloud_smtp_env.path = "/run/secrets/nextcloud_smtp_env";
              };
              inherit inputs;
              lib = {}; pkgs = {};
            };
            stone = module inputs.env-secrets.networking;
            v = stone.virtualisation;
            inherit (stone.services) nginx;
            hosts = nginx.virtualHosts;
          in
        ''' + assertions
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            src, store, home = (Path(tmp) / name for name in ('source', 'store', 'home'))
            d.snapshot(src, b'{}', 'stonebark')
            store.mkdir()
            home.mkdir()
            result = d.isolated(store, home, d.tool('nix-instantiate'), '--store', 'dummy://',
                                '--eval', '--strict', '--json', '--restrict-eval', '--option', 'allowed-uris', '',
                                '--option', 'allow-import-from-derivation', 'false', '--option', 'substituters', '',
                                '-I', f'src={src}', '--expr', expression, source=src)
            self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b'true\n', b''))

    def test_stonebark_actual_stop(self):
        self.check_stonebark('''
          let actual = stone.systemd.services.podman-actualBudget.serviceConfig or {};
          in
          assert (actual.SuccessExitStatus or null) == "143";
          assert (actual.RestartForceExitStatus or null) == "143";
          true
        ''')

    def test_stonebark_nextcloud_smtp(self):
        self.check_stonebark('''
          let
            inherit (v.oci-containers) containers;
            smtp = stone.sops.secrets.nextcloud_smtp_env or {};
            db = "/run/secrets/nextcloud_env";
            mail = "/run/secrets/nextcloud_smtp_env";
          in
          assert containers.nextcloud.environmentFiles == [ db mail ];
          assert containers.nextcloud-db.environmentFiles == [ db ];
          assert (smtp.restartUnits or []) == [ "podman-nextcloud.service" ];
          assert containers.nextcloud.environment == {
            POSTGRES_HOST = "nextcloud-db";
            POSTGRES_DB = "nextcloud";
            REDIS_HOST = "nextcloud-redis";
            SMTP_HOST = "mail.smtp2go.com";
            SMTP_PORT = "465";
            SMTP_SECURE = "ssl";
            SMTP_AUTHTYPE = "LOGIN";
            MAIL_FROM_ADDRESS = "nextcloud";
          };
          true
        ''')

    def test_stonebark_nextcloud_existing_installation(self):
        self.check_stonebark('''
          let
            guard = stone.systemd.services.podman-nextcloud.unitConfig or {};
            html = "/var/lib/nextcloud/html";
            target = "${html}/config/stonebark.config.php";
          in
          assert (guard.AssertFileNotEmpty or []) == [
            "${html}/version.php" "${html}/config/config.php" "!${target}"
          ];
          assert guard.AssertPathIsSymbolicLink == [ "!${html}" "!${html}/config" "!${target}" ];
          true
        ''')

    def test_stonebark_nextcloud_cli_url(self):
        self.check_stonebark('''
          let
            inherit (inputs.env-secrets.networking.dns) riverfall;
            mount = domain: let
              host = module {
                dns.riverfall = riverfall // {
                  nextcloud = riverfall.nextcloud // { inherit domain; };
                };
              };
            in builtins.elemAt host.virtualisation.oci-containers.containers.nextcloud.volumes 1;
          in
          assert mount "cloud.example.invalid" != mount riverfall.nextcloud.domain;
          assert builtins.all (bad: !(builtins.tryEval (mount bad)).success)
            [ "" "bad'host" "cloud.example.invalid/path" "user@cloud.example.invalid" ];
          true
        ''')

    def test_stonebark_nextcloud_cron(self):
        self.check_stonebark('''
          let
            units = (import <src/hosts/stonebark/nextcloud-cron.nix> { pkgs = {}; }).systemd;
            timer = units.timers.nextcloud-cron;
            job = units.services.nextcloud-cron;
          in
          assert timer.wantedBy == [ "timers.target" ];
          assert timer.timerConfig.OnBootSec == "5min" && timer.timerConfig.OnUnitActiveSec == "5min";
          assert job.serviceConfig.Type == "oneshot" && !(job.serviceConfig.RemainAfterExit or false);
          assert job.after == [ "podman-nextcloud.service" ];
          assert (job.wants or []) == [] && (job.requires or []) == [] && (job.wantedBy or []) == [];
          true
        ''')

    def test_stonebark_homebox(self):
        self.check_stonebark('''
          let
            box = import <src/hosts/stonebark/homebox.nix> {
              config.hostSpec.networking = inputs.env-secrets.networking;
              config.sops.secrets.homebox_pepper.path = "/run/secrets/homebox_pepper";
            };
            app = box.virtualisation.oci-containers.containers.homebox;
            inherit (app) environment;
          in
          assert app.networks == [ "none" ] && (app.ports or []) == [];
          assert builtins.elem "/run/homebox-access/socket:/socket" app.volumes;
          assert builtins.elem "--security-opt=no-new-privileges" app.extraOptions;
          assert builtins.elem "--read-only" app.extraOptions;
          assert environment.HBOX_OPTIONS_ALLOW_REGISTRATION == "false" && environment.HBOX_DEMO == "false";
          assert environment.HBOX_OPTIONS_HOSTNAME == "https://homebox.example.invalid";
          assert (app.environmentFiles or []) == [];
          assert builtins.elem "/run/secrets/homebox_pepper:/pepper:ro" app.volumes;
          assert app.entrypoint == "/bin/sh" && builtins.head app.cmd == "-ec";
          assert !(environment ? HBOX_AUTH_API_KEY_PEPPER);
          assert (box.users.groups.homebox.members or []) == [];
          assert box.systemd.services.nginx.serviceConfig.SupplementaryGroups == [ "homebox" ];
          assert ! (box ? networking || box ? services);
          true
        ''')

    def test_stonebark_gatus(self):
        self.check_stonebark('''
          let
            monitor = network: (import <src/hosts/stonebark/gatus.nix> {
              config.hostSpec.networking = network;
              lib.mkForce = x: x;
            }).services.gatus;
            network = inputs.env-secrets.networking;
            inherit (network.dns) riverfall;
            gatus = monitor network;
            inherit (gatus.settings) endpoints;
            alternate = monitor {
              dns.riverfall = riverfall // {
                actual.domain = "alternate.example.invalid";
                homebox.domain = "inventory.example.invalid";
              };
            };
          in
          assert gatus.enable && !gatus.openFirewall;
          assert gatus.settings.web.address == "127.0.0.1" && gatus.settings.storage.type == "memory";
          assert !(gatus.settings ? alerting);
          assert builtins.all (e: e.interval == "5m" && e.client.ignore-redirect
            && !e.client.insecure && !(e ? alerts)
            && builtins.elem "[CERTIFICATE_EXPIRATION] > 336h" e.conditions) endpoints;
          assert map (e: e.url) endpoints == [ "https://budget.example.invalid/health"
            "https://files.example.invalid/status.php" "https://agent.example.invalid/"
            "https://homebox.example.invalid/api/v1/status" ];
          assert (builtins.head alternate.settings.endpoints).url == "https://alternate.example.invalid/health";
          assert builtins.elem "[BODY].status == UP" (builtins.head endpoints).conditions;
          assert builtins.elem "[BODY].needsDbUpgrade == false" (builtins.elemAt endpoints 1).conditions;
          assert builtins.elem "[STATUS] == 302" (builtins.elemAt endpoints 2).conditions;
          assert (builtins.elemAt alternate.settings.endpoints 3).url == "https://inventory.example.invalid/api/v1/status";
          assert (builtins.elemAt endpoints 3).name == "Homebox";
          assert (builtins.elemAt endpoints 3).conditions == [
            "[STATUS] == 200" "[BODY].health == true" "[BODY].demo == false"
            "[BODY].allowRegistration == false" "[CERTIFICATE_EXPIRATION] > 336h"
          ];
          true
        ''')

    def test_stonebark_services(self):
        self.check_stonebark('''
          let
            check = services nginx;
            inherit (v.oci-containers) containers;
            inherit (containers) nextcloud;
            change = name: attrs: check (v // {
              oci-containers = v.oci-containers // {
                containers = containers // { ${name} = containers.${name} // attrs; };
              };
            });
            app = change "nextcloud";
            html = "/var/lib/nextcloud/html:/var/www/html";
            fragment = builtins.elemAt nextcloud.volumes 1;
            replace = old: new: app { volumes = [ html (builtins.replaceStrings [ old ] [ new ] fragment) ]; };
          in
          assert check v;
          assert !(app { volumes = [ html ]; });
          assert !(app { volumes = [ fragment ]; });
          assert !(replace ":ro" ":rw");
          assert !(replace "stonebark.config.php:ro" "config.php:ro");
          assert !(change "nextcloud-db" { volumes = nextcloud.volumes; });
          assert !(change "nextcloud-redis" { volumes = [ fragment ]; });
          assert !(change "actualBudget" { ports = [ "18081:5006" ]; });
          assert !(app { ports = [ "18082:80" ]; });
          assert !(app { ports = nextcloud.ports ++ [ "[::]:18082:80" ]; });
          assert !(change "nextcloud-db" { ports = [ "5432:5432" ]; });
          assert !(change "nextcloud-redis" { ports = [ "6379:6379" ]; });
          assert !(app { dependsOn = [ "nextcloud-db" ]; });
          assert !(app { dependsOn = [ "nextcloud-redis" ]; });
          assert !(app { environment = nextcloud.environment // { POSTGRES_HOST = "wrong"; }; });
          assert !(app { environment = nextcloud.environment // { REDIS_HOST = "wrong"; }; });
          assert !(app { environment = nextcloud.environment // { POSTGRES_DB = "wrong"; }; });
          assert !(check (v // { podman.defaultNetwork.settings.dns_enabled = false; }));
          true
        ''')

    def test_stonebark_targets(self):
        self.check_stonebark('''
          let
            inherit (inputs.env-secrets.networking.dns) riverfall;
            targets = actual: nextcloud: module {
              dns.riverfall = riverfall // {
                actual = riverfall.actual // { target = actual; };
                nextcloud = riverfall.nextcloud // { target = nextcloud; };
              };
            };
            changed = targets "127.0.0.1:19001" "127.0.0.1:19002";
            inherit (changed.services.nginx) virtualHosts;
            inherit (changed.virtualisation.oci-containers) containers;
            rejected = value: !(builtins.tryEval (builtins.deepSeq value true)).success;
            unsafe = [ "0.0.0.0:18081" "18081" "127.0.0.1:0" "127.0.0.1:65536" "127.0.0.1:18081/udp" ];
          in
          assert virtualHosts."budget.example.invalid".locations."/".proxyPass == "http://127.0.0.1:19001";
          assert virtualHosts."files.example.invalid".locations."/".proxyPass == "http://127.0.0.1:19002";
          assert containers.actualBudget.ports == [ "127.0.0.1:19001:5006" ];
          assert containers.nextcloud.ports == [ "127.0.0.1:19002:80" ];
          assert builtins.all (bad:
            rejected (targets bad riverfall.nextcloud.target).virtualisation.oci-containers.containers.actualBudget.ports
            && rejected (targets riverfall.actual.target bad).virtualisation.oci-containers.containers.nextcloud.ports
          ) unsafe;
          true
        ''')

    def test_stonebark_ingress(self):
        self.check_stonebark('''
          let
            budget = "budget.example.invalid";
            files = "files.example.invalid";
            agent = "agent.example.invalid";
            box = "homebox.example.invalid";
            change = name: attrs: services (nginx // {
              virtualHosts = hosts // { ${name} = hosts.${name} // attrs; };
            }) v;
            at = name: path: attrs: change name {
              locations = hosts.${name}.locations // { ${path} = hosts.${name}.locations.${path} // attrs; };
            };
            location = name: at name "/";
            replace = name: old: new: location name {
              extraConfig = builtins.replaceStrings [ old ] [ new ] hosts.${name}.locations."/".extraConfig;
            };
          in
          assert services nginx v;
          assert !(change files { forceSSL = false; });
          assert !(change files { extraConfig = ""; });
          assert !(change budget { inherit (hosts.${files}) extraConfig; });
          assert !(at files "= /.well-known/caldav" { extraConfig = "add_header X-Test 1;"; });
          assert builtins.all (bad: !(change files {
            extraConfig = builtins.replaceStrings [ "15552000" ] [ bad ] hosts.${files}.extraConfig;
          })) [ "0" "15552000; includeSubDomains" "15552000; preload" ];
          assert !(at files "= /.well-known/caldav" { return = "301 http://$server_name/remote.php/dav/"; });
          assert !(at files "= /.well-known/carddav" { return = "301 https://$server_name/"; });
          assert !(change files { locations = builtins.removeAttrs hosts.${files}.locations [ "= /.well-known/carddav" ]; });
          assert !(change budget { enableACME = false; });
          assert !(location budget { proxyWebsockets = false; });
          assert !(location files { proxyPass = "http://127.0.0.1:18081"; });
          assert !(replace budget "X-Forwarded-Proto https" "X-Forwarded-Proto http");
          assert !(replace files "X-Forwarded-Host" "X-Wrong-Host");
          assert !(replace agent "deny all;" "");
          assert !(replace agent "deny all;" "allow all; deny all;");
          assert hosts ? ${box};
          assert !(change box { forceSSL = false; });
          assert !(change box { enableACME = false; });
          assert !(location box { proxyPass = "http://127.0.0.1:3100"; });
          assert !(replace box "deny all;" "");
          assert !(replace box "allow 192.168.0.0/24;" "allow all;");
          assert !(replace box "allow ::1;" "allow ::/0;");
          assert !(replace box "X-Forwarded-For $remote_addr" "X-Forwarded-For $http_x_forwarded_for");
          assert !(change box { locations = hosts.${box}.locations // {
            "= /api/v1/users/register".return = "200";
          }; });
          assert !(location "_" { return = "200"; });
          true
        ''')

    def test_breezora_snapshot(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            src = Path(tmp) / 'mac'
            d.snapshot(src, b'{}', 'breezora')
            modules = 'hosts/common/home-manager/modules/'
            required = {
                'hosts/breezora/breezora.nix', 'hosts/breezora/breezora-home-manager.nix',
                'common/utility/host-spec.nix', modules + 'alacritty.toml',
                modules + 'tmux-module/tmux-breezora.nix',
                modules + 'tmux-module/tmux-session-envconfig.sh',
                modules + 'tmux-module/tmux-session-selfhost.sh',
            }
            shared = {p for p in d.tracked() if p.startswith('hosts/common/home-manager/')
                      and p.endswith(('.nix', '.lua')) and not p.endswith('/tmux-dev-dsk.nix')}
            self.assertEqual({str(p.relative_to(src)) for p in src.rglob('*') if p.is_file()}, {
                'flake.nix', 'modules/flake-compat.nix', 'modules/shared/lib.nix',
                'tests/synthetic/evaluate.nix', 'tests/synthetic/public.json', *map(str, d.FILES),
                *shared, *required,
            })
            self.assertNotIn(b'inputs =', (src / 'flake.nix').read_bytes())
            paths = set(d.tracked())
            for name in (*required, *d.FILES):
                with patch.object(d, 'tracked', return_value=sorted(paths - {str(name)})), \
                        self.assertRaises(d.Failure):
                    d.snapshot(Path(tmp) / 'missing', b'{}', 'breezora')

    def test_iso_snapshot(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            src = Path(tmp) / 'source'
            key = Path('common/users/authorized-key.pub')
            paths = set(d.tracked()) - {str(key)}
            with patch.object(d, 'tracked', return_value=sorted(paths)):
                d.snapshot(src, b'{}', 'iso')
            self.assertEqual({str(p.relative_to(src)) for p in src.rglob('*') if p.is_file()}, {
                'flake.nix', 'modules/flake-compat.nix', 'modules/shared/lib.nix',
                'tests/synthetic/evaluate.nix', 'tests/synthetic/public.json', *map(str, d.FILES),
                'common/core/core.nix', 'common/utility/host-spec.nix', 'hosts/iso/iso.nix',
                'common/users/user-primary.nix', str(key),
            })
            self.assertEqual((src / key).read_bytes(), b'')
            self.assertNotIn(b'inputs =', (src / 'flake.nix').read_bytes())
            for name in (*d.FILES, 'hosts/iso/iso.nix'):
                with patch.object(d, 'tracked', return_value=sorted(paths - {str(name)})), \
                        self.assertRaises(d.Failure):
                    d.snapshot(Path(tmp) / 'missing', b'{}', 'iso')

    def test_isolation(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            work = Path(tmp)
            store = work / 'store'
            store.mkdir()
            home = work / 'home'
            home.mkdir()
            canary = work / 'not-granted'
            canary.write_text('no')
            nix = d.tool('nix-instantiate')
            result = d.isolated(store, home, nix, '--store', 'dummy://', '--eval', '--restrict-eval',
                                '--option', 'allow-import-from-derivation', 'false', '--option', 'builders', '',
                                '--option', 'substituters', '', '-I', f'probe={work}', '--expr',
                                'builtins.readFile <probe/not-granted>')
            self.assertEqual((result.returncode, result.stdout), (1, b''))
            self.assertIn(f"opening '{canary}': Permission denied".encode(), result.stderr)
            for trace in (None, b'socket()'):
                def fake(*cmd, env):
                    self.assertIn('inject=socket:error=EPERM', cmd)
                    self.assertIn('-Ucn', cmd)
                    self.assertIn('--landlock-access', cmd)
                    if trace is not None:
                        Path(cmd[cmd.index('-o') + 1]).write_bytes(trace)
                    return subprocess.CompletedProcess(cmd, 0, b'', b'')
                with patch.object(d, 'run_process', fake), self.assertRaises((d.Failure, FileNotFoundError)):
                    d.isolated(store, home, nix, '--version')

    def test_missing_store(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            result = subprocess.run([sys.executable, '-I', '-B', 'tools/devdsk.py', tmp + '/missing'],
                                    env=dict(os.environ, TMPDIR=tmp), capture_output=True, timeout=15)
            self.assertEqual((result.returncode, result.stdout, result.stderr),
                             (1, b'', b'invalid prepared store\n'))
            self.assertEqual(os.listdir(tmp), [])

    def test_target_selection(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            valid = ('stonebark', 'DevDsk', 'iso', 'breezora', 'stonebark-hosts')
            for target in (*valid, 'ISO', '', 'stonebark; abort', 'Breezora', 'breezora-unfilled'):
                result = subprocess.run([sys.executable, '-I', '-B', 'tools/devdsk.py', tmp + '/missing', target],
                                        env=dict(os.environ, TMPDIR=tmp), capture_output=True, timeout=15)
                expected = (b'invalid prepared store\n' if target in valid
                            else b'unsupported target\n')
                self.assertEqual((result.returncode, result.stdout, result.stderr), (1, b'', expected))
            self.assertEqual(os.listdir(tmp), [])

    def test_isolated_trace_and_close(self):
        graph = b'{"nodes":{}}'
        path = b'/nix/store/' + b'0' * 32 + b'-source\n'
        nar = b'sha256-' + b'A' * 43 + b'=\n'
        with tempfile.TemporaryDirectory() as tmp, patch.object(d.tempfile, 'tempdir', tmp), \
                patch.object(d, 'prepared', return_value=Path(tmp) / 'store'), \
                patch.object(d.sources, 'project', return_value=graph), \
                patch.object(d.sources, 'GRAPH', d.hashlib.sha256(graph).hexdigest()), \
                patch.object(d, 'inventory'), patch.object(d, 'snapshot'), patch.object(d, 'record'), \
                patch.object(d, 'capture', return_value=b''), patch.object(subprocess, 'Popen') as launch:
            proc = launch.return_value

            def communicate(timeout):
                cmd = launch.call_args.args[0]
                code, out, err = next(results)
                proc.returncode = code
                if launch.call_count == count and close:
                    proc.__exit__.side_effect = OSError
                if launch.call_count < count or valid:
                    cmd[cmd.index('-o') + 1].write_bytes(b'')
                return out, err

            proc.communicate.side_effect = communicate
            store = [(0, out, b'') for out in (b'{}', b'', path, nar)]
            positive = (0, b'data', d.ISO_WARNING)
            for replies, valid, close, expected in [
                ([*store, positive], False, False, 'positive stderr invalid'),
                ([*store, positive, (1, b'', b'CANARY')], False, False, 'negative exit invalid'),
                ([*store, positive], True, True, 'positive io valid'),
                ([*store, (0, b'data', b'')], True, True, 'positive invalid valid'),
                ([*store, positive, (0, b'', b'')], True, True, 'negative invalid valid'),
                ([store[0]], False, True, 'path-info invalid invalid'),
                ([store[0]], True, True, 'path-info io valid'),
                ([store[0], (0, b'extra', b'')], True, True, 'verify invalid valid'),
                ([(1, b'', b'M1D1 iso verify signal invalid\n')], True, False, 'path-info exit valid'),
                ([(-15, b'', b'CANARY')], True, True, 'path-info signal valid'),
                ([(17, b'', b'CANARY')], False, True, 'path-info exit invalid'),
            ]:
                launch.reset_mock()
                proc.__exit__.side_effect = None
                count, results = len(replies), iter(replies)
                with self.subTest(expected=expected):
                    with self.assertRaises((d.Failure, OSError)) as raised:
                        d.evaluate('fixture', 'iso')
                    self.assertEqual(record(detail(raised.exception)), 'M1D1 iso ' + expected)
                    self.assertEqual(launch.call_count, count)

    def test_runtime_close(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(subprocess, 'Popen') as launch:
            proc = launch.return_value
            proc.returncode = 0
            proc.__exit__.side_effect = OSError
            for out, reason in [(b'bad path\n', 'invalid'), (b'', 'io')]:
                launch.reset_mock()
                proc.communicate.return_value = out, b''
                with self.assertRaises((d.Failure, OSError)) as raised:
                    d.isolated(Path(tmp), Path(tmp) / 'home', d.tool('nix'))
                error = detail(raised.exception)
                self.assertEqual((error.operation, error.reason, error.trace), ('runtime', reason, '-'))
                launch.assert_called_once()

    def test_isolated_contract_failure(self):
        graph = b'{"nodes":{}}'
        path = b'/nix/store/' + b'0' * 32 + b'-source\n'
        nar = b'sha256-' + b'A' * 43 + b'=\n'
        with tempfile.TemporaryDirectory() as tmp, patch.object(d.tempfile, 'tempdir', tmp), \
                patch.object(d, 'prepared', return_value=Path(tmp) / 'store'), \
                patch.object(d.sources, 'project', return_value=graph), \
                patch.object(d.sources, 'GRAPH', d.hashlib.sha256(graph).hexdigest()), \
                patch.object(d, 'inventory'), patch.object(d, 'snapshot'), patch.object(d, 'record'):
            for outputs, op in [([b'{}', b'extra'], 'verify'), ([b'{}', b'', path, nar, b'data'], 'negative')]:
                results = [subprocess.CompletedProcess([], 0, out, b'') for out in outputs]
                results.append(subprocess.CompletedProcess([], 1, b'', b'not the expected rejection\n'))
                with patch.object(d, 'isolated', side_effect=results), self.assertRaises(d.Failure) as raised:
                    d.evaluate('fixture')
                error = raised.exception
                self.assertEqual((error.operation, error.reason, error.trace), (op, 'invalid', 'valid'))


if __name__ == '__main__':
    unittest.main()
