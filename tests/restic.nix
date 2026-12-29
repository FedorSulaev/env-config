# Standalone NixOS VM; pass the reviewed public nixpkgs path, never a host flake.
{ nixpkgs }:
let
  pkgs = import nixpkgs {
    system = "x86_64-linux";
    config = { };
    overlays = [ ];
  };
in
pkgs.testers.runNixOSTest {
  name = "stonebark-restic";
  nodes.machine =
    { lib, ... }:
    {
      imports = [ ../hosts/stonebark/restic.nix ];
      options.sops.secrets = lib.mkOption {
        type = lib.types.attrsOf lib.types.anything;
      };
      config = {
        environment.systemPackages = [
          pkgs.restic
          pkgs.jq
          pkgs.sqlite
        ];
        systemd.services =
          (lib.genAttrs
            [
              "podman-actualBudget"
              "podman-homebox"
              "podman-nextcloud"
              "hermes-agent"
            ]
            (name: {
              wantedBy = [ "multi-user.target" ];
              serviceConfig.Type = "oneshot";
              serviceConfig.RemainAfterExit = true;
              script = if name == "podman-homebox" then "test ! -f /run/fail-restart" else "true";
              preStop = "touch /run/stopped-${name}";
            })
          )
          // {
            restic-backups-stonebark.unitConfig.StartLimitIntervalSec = 0;
            restic-backups-stonebark.path = lib.mkBefore [
              (pkgs.writeShellScriptBin "systemctl" ''
                if test -e /run/stall-retry && test "$*" = 'start podman-homebox.service'; then
                  if test ! -e /run/start-failed; then
                    touch /run/start-failed
                    exit 1
                  fi
                  test -f /var/lib/stonebark-backup/capture/homebox/item || exit 1
                  exec ${pkgs.coreutils}/bin/sleep 75
                fi
                exec ${pkgs.systemd}/bin/systemctl "$@"
              '')
              (pkgs.writeShellScriptBin "smartctl" ''
                test "$1" = -H && test "$2" = /dev/vdc
              '')
              (pkgs.writeShellScriptBin "podman" ''
                test "$1 $2 $3 $4" = 'exec nextcloud-db sh -ec' || exit 1
                test ! -e /run/fail-dump || exit 1
                if test -e /run/interrupt; then touch /run/dumping; sleep 90; fi
                exec ${pkgs.util-linux}/bin/runuser -u postgres -- ${pkgs.coreutils}/bin/env PATH=${pkgs.postgresql_17}/bin ${pkgs.bash}/bin/bash -ec "$5"
              '')
              (pkgs.writeShellScriptBin "cp" ''
                ${pkgs.coreutils}/bin/cp "$@" || exit 1
                test ! -e /run/fail-copy
              '')
            ];
          };
        services = {
          postgresql = {
            enable = true;
            package = pkgs.postgresql_17;
            ensureDatabases = [ "nextcloud" ];
          };
          stonebarkBackup.enable = true;
          stonebarkBackup.nightly = true;
          # Exercise the native service's non-zero backup path after a snapshot.
          restic.backups.stonebark.package = pkgs.writeShellScriptBin "restic" ''
            ${pkgs.restic}/bin/restic "$@" || exit $?
            if test -e /run/incomplete; then exit 3; fi
          '';
        };
        virtualisation = {
          memorySize = 1536;
          emptyDiskImages = [
            1024
            512
          ];
          fileSystems = {
            "/var/lib" = {
              device = "/dev/vdb";
              fsType = "btrfs";
              autoFormat = true;
            };
            "/srv/storage" = {
              device = "/dev/vdc";
              fsType = "btrfs";
              autoFormat = true;
            };
          };
        };
      };
    };
  testScript = ''
    machine.wait_for_unit("multi-user.target")
    machine.wait_for_unit("postgresql.service")
    pg = "runuser -u postgres -- "
    machine.succeed(pg + "psql -d nextcloud -c 'CREATE TABLE probe AS SELECT 42 AS n'")
    machine.succeed("systemctl is-active restic-backups-stonebark.timer")
    machine.succeed("systemctl cat restic-backups-stonebark.timer | grep -Fx 'OnCalendar=*-*-* 06:17:00'")
    machine.succeed("test $(systemctl show -p Persistent --value restic-backups-stonebark.timer) = no")
    # Do not let the wall clock trigger a second backup during fault injection.
    machine.succeed("systemctl stop restic-backups-stonebark.timer")
    machine.fail("systemctl start restic-backups-stonebark.service")
    machine.succeed("test ! -e /srv/storage/backups")
    repo = "/srv/storage/backups/stonebark"
    job = "systemctl start restic-backups-stonebark.service"
    env = f"export RESTIC_REPOSITORY={repo} RESTIC_PASSWORD_FILE=/run/secrets/restic_password; "
    machine.succeed(env + "umask 077; mkdir -p /run/secrets $RESTIC_REPOSITORY; "
                    "head -c 32 /dev/urandom | base64 > $RESTIC_PASSWORD_FILE; restic init")
    machine.succeed(env + "findmnt -rnM /srv/storage -o UUID > /run/secrets/restic_identity; "
                    "restic cat config | jq -r .id >> /run/secrets/restic_identity; "
                    "chmod 400 /run/secrets/restic_*; "
                    "for dir in actualbudget homebox nextcloud/html hermes; do "
                    "mkdir -p /var/lib/$dir; echo original > /var/lib/$dir/item; done")
    machine.succeed("sqlite3 /var/lib/homebox/test.db 'CREATE TABLE sample AS SELECT 37 AS n'")
    state = "/var/lib/stonebark-backup"
    receipt = "/srv/storage/backups/stonebark.receipt"
    # Guard failures must precede the very first stop or repository write.
    machine.succeed("systemctl stop srv-storage.mount")
    machine.fail(job)
    machine.succeed("test ! -e /srv/storage/backups && systemctl start srv-storage.mount")
    machine.succeed(f"mv {repo} {repo}.offline")
    machine.fail(job)
    machine.succeed(f"test ! -e {repo} && mv {repo}.offline {repo}")
    machine.succeed("mount -o remount,ro /srv/storage")
    machine.fail(job)
    machine.succeed("mount -o remount,rw /srv/storage")
    identity = "/run/secrets/restic_identity"
    machine.succeed(f"cp {identity} /run/identity")
    for edit in ["1s/^/wrong/", "2s/^/wrong/"]:
        machine.succeed(f"sed '{edit}' /run/identity > {identity}")
        machine.fail(job)
    machine.succeed(f"cp /run/identity {identity} && chmod 755 {repo}")
    machine.fail(job)
    machine.succeed(env + f"chmod 700 {repo}; mv $RESTIC_PASSWORD_FILE /run/saved-key")
    machine.fail(job)
    machine.succeed(env + "umask 077; head -c 32 /dev/urandom | base64 > $RESTIC_PASSWORD_FILE")
    machine.fail(job)
    machine.succeed(env + "mv /run/saved-key $RESTIC_PASSWORD_FILE; test -z \"$(ls /run/stopped-* 2>/dev/null)\"")
    machine.succeed("systemctl stop hermes-agent")
    machine.fail(job)
    machine.fail("systemctl is-active hermes-agent")
    machine.succeed("systemctl start hermes-agent")
    machine.succeed(f"test ! -e {receipt} && test ! -e {state}/capture")
    machine.succeed(f"mkdir {state}/capture && echo orphan > {state}/capture/sentinel")
    machine.fail(job)
    machine.succeed(f"grep -x orphan {state}/capture/sentinel && mv {state}/capture {state}/orphan")
    machine.succeed(job)
    machine.succeed(f"test -s {receipt} && cp {receipt} /run/first")
    machine.succeed(f"test -f {state}/checked && test -f {state}/read-all")
    machine.succeed("stonebark-backup-status")
    machine.succeed(env + f"restic check --read-data && restic restore $(cut -d' ' -f1 {receipt}) --target /restore --verify")
    for data in ["actualbudget", "homebox", "nextcloud", "hermes"]:
        machine.succeed(f"grep -x original /restore/var/lib/stonebark-backup/capture/{data}/item")
    restored = f"/restore{state}/capture"
    machine.succeed(f"test -s {restored}/globals.sql && test ! -e {state}/capture")
    machine.succeed(pg + "createdb restored")
    machine.succeed(pg + f"pg_restore --exit-on-error -d restored < {restored}/nextcloud.dump")
    machine.succeed(pg + "psql -d restored -Atc 'SELECT n FROM probe' | grep -x 42")
    machine.succeed(f"sqlite3 {restored}/homebox/test.db 'SELECT n FROM sample' | grep -x 37")
    def unchanged():
        for unit in ["hermes-agent", "podman-homebox", "podman-nextcloud", "podman-actualBudget"]:
            machine.succeed(f"systemctl is-active {unit} && test -e /run/stopped-{unit}")
        machine.succeed(f"cmp /run/first {receipt} && test ! -e {state}/capture")

    machine.succeed("touch /run/fail-restart")
    machine.fail(job)
    machine.succeed("systemctl is-failed podman-homebox")
    machine.succeed(f"cmp /run/first {receipt} && test -f {state}/pending")
    machine.succeed(f"test ! -e {state}/capture")
    machine.succeed("rm /run/fail-restart && systemctl reset-failed podman-homebox && systemctl start podman-homebox")
    unchanged()
    for flag in ["fail-dump", "fail-copy"]:
        machine.succeed(f"touch /run/{flag}")
        machine.fail(job)
        machine.succeed(f"rm /run/{flag}")
        unchanged()
    machine.succeed("touch /run/stall-retry")
    machine.fail(job)
    machine.succeed("test -f /run/start-failed && journalctl -u restic-backups-stonebark.service -o cat "
                    "| grep -Fx 'stonebark backup cleanup failed: systemctl timed out'")
    machine.succeed(f"test ! -e {state}/capture && test -f {state}/pending && cmp /run/first {receipt}")
    machine.fail("systemctl is-active podman-homebox")
    machine.succeed("rm /run/stall-retry /run/start-failed && systemctl start podman-homebox")
    unchanged()
    machine.succeed("touch /run/interrupt; " + job + " --no-block")
    machine.wait_until_succeeds("test -e /run/dumping", timeout=40)
    machine.succeed("systemctl stop restic-backups-stonebark.service")
    unchanged()
    machine.succeed(env + "restic snapshots --json | jq -e 'length == 1'")
    machine.succeed("rm /run/interrupt; touch /run/incomplete")
    machine.fail(job)
    unchanged()
    machine.succeed(env + "restic snapshots --json | jq -e 'length == 2'")
    machine.fail("stonebark-backup-status")
    machine.succeed(f"rm /run/incomplete; touch -d '8 days ago' {state}/checked")
    machine.succeed(job)
    machine.succeed("stonebark-backup-status")
    machine.succeed(f"test {state}/checked -nt {state}/read-all")
    for stamp in ["checked", "read-all"]:
        machine.succeed(f"cp -p {state}/{stamp} /run/saved-stamp && touch -d tomorrow {state}/{stamp}")
        machine.fail("stonebark-backup-status")
        machine.succeed(f"touch -r /run/saved-stamp {state}/{stamp}")
        machine.succeed("stonebark-backup-status")
    machine.succeed(f"cut -d' ' -f1 /run/first | sed 's/$/ 1/' > {receipt}")
    machine.fail("stonebark-backup-status")
  '';
}
