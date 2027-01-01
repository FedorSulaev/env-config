{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.stonebarkBackup;
  nextcloud = config.virtualisation.oci-containers.containers ? nextcloud;
  pending = "/var/lib/nextcloud/.restore-pending";
  python = "${pkgs.python3}/bin/python3 -IB ${./restic.py}";
  hook = action: ''
    #!${pkgs.runtimeShell}
    exec ${
      lib.optionalString (action == "prepare") "${pkgs.coreutils}/bin/timeout -k 30s 15m "
    }${python} ${action}
  '';
in
{
  options.services.stonebarkBackup.enable = lib.mkEnableOption "Stonebark service backups";
  options.services.stonebarkBackup.nightly = lib.mkEnableOption "nightly Stonebark backup downtime";
  config = lib.mkIf cfg.enable {
    environment.systemPackages = [
      (pkgs.writeShellScriptBin "stonebark-restore" ''
        exec ${pkgs.coreutils}/bin/env -i HOME=/root PATH=${
          lib.makeBinPath [
            pkgs.restic
            pkgs.util-linux
            pkgs.systemd
            pkgs.podman
            pkgs.coreutils
          ]
        } ${pkgs.python3}/bin/python3 -IB ${./restore.py} "$@"
      '')
      (pkgs.writeShellScriptBin "stonebark-backup-status" ''
        export PATH=${lib.makeBinPath [ pkgs.util-linux ]}
        exec ${python} status
      '')
    ];
    sops.secrets.restic_password = {
      owner = "root";
      mode = "0400";
      path = "/run/secrets/restic_password";
    };
    sops.secrets.restic_identity = {
      owner = "root";
      mode = "0400";
    };
    services.restic.backups.stonebark = {
      repository = "/srv/storage/backups/stonebark";
      passwordFile = config.sops.secrets.restic_password.path;
      initialize = false;
      createWrapper = false;
      extraBackupArgs = [
        "--quiet"
        "--tag \${INVOCATION_ID}"
      ];
      backupPrepareCommand = hook "prepare";
      backupCleanupCommand = hook "cleanup";
      paths = [ "/var/lib/stonebark-backup/capture" ];
      timerConfig =
        if cfg.nightly then
          {
            # Outside the Nextcloud maintenance window in both Bucharest offsets.
            OnCalendar = "*-*-* 06:17:00";
            Persistent = false;
          }
        else
          null;
    };
    systemd.services = {
      # An interrupted cutover must not publish half a pair or back it up on boot.
      podman-nextcloud = lib.mkIf nextcloud {
        unitConfig.ConditionPathExists = [
          "|!${pending}"
          "|/run/stonebark-restore-testing"
        ];
      };
      nextcloud-cron = lib.mkIf nextcloud {
        unitConfig.ConditionPathExists = "!${pending}";
      };
      nextcloud-office = lib.mkIf nextcloud {
        unitConfig.ConditionPathExists = "!${pending}";
      };
      restic-backups-stonebark = {
        unitConfig.ConditionPathExists = "!${pending}";
        path = with pkgs; [
          restic
          btrfs-progs
          smartmontools
          util-linux
          podman
          systemd
          coreutils
        ];
        serviceConfig = {
          StateDirectory = "stonebark-backup";
          StateDirectoryMode = "0700";
          RuntimeDirectoryMode = "0700";
          UMask = "0077";
          BindPaths = [ "/srv/storage" ];
          ExecStartPost = "${python} verify";
          TimeoutStartSec = "10h";
          TimeoutStopSec = "10min";
        };
      };
    };
  };
}
