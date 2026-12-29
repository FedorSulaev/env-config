{ pkgs, ... }:
{
  systemd.timers.nextcloud-cron = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "5min";
      OnUnitActiveSec = "5min";
      AccuracySec = "1s";
    };
  };

  systemd.services.nextcloud-cron = {
    description = "Run Nextcloud background jobs";
    # Order only: never start a stopped container for a timer tick.
    after = [ "podman-nextcloud.service" ];
    path = [
      pkgs.systemd
      pkgs.podman
    ];
    serviceConfig = {
      Type = "oneshot";
      TimeoutStartSec = "12min";
      ExecStart = "${pkgs.python3}/bin/python3 -IB ${./nextcloud_cron.py}";
    };
  };
}
