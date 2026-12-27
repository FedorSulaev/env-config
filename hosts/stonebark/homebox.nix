{ config, ... }:
{
  # Only the proxy unit needs supplementary socket access, not login users.
  users.groups.homebox.gid = 65532;
  systemd.services.nginx.serviceConfig.SupplementaryGroups = [ "homebox" ];
  users.users.homebox = {
    uid = 65532;
    isSystemUser = true;
    group = "homebox";
  };
  systemd.tmpfiles.rules = [
    "d /var/lib/homebox 0700 homebox homebox -"
    "d /run/homebox-access 0710 root homebox -"
    "d /run/homebox-access/socket 0750 homebox homebox -"
  ];

  sops.secrets.homebox_pepper = {
    owner = "homebox";
    mode = "0400";
    restartUnits = [ "podman-homebox.service" ];
  };

  virtualisation.oci-containers.containers.homebox = {
    # sysadminsmedia/homebox:0.27.1-rootless, linux/amd64
    image = "docker.io/sysadminsmedia/homebox@sha256:0d90e0ea77f582e774e0345892e2daac285c58b612dc380670a86f0648482978";
    user = "65532:65532";
    networks = [ "none" ];
    capabilities.ALL = false;
    extraOptions = [
      "--security-opt=no-new-privileges"
      "--read-only"
      "--ulimit=core=0:0"
      "--no-healthcheck" # Image probe expects TCP; use /api/v1/status over the socket.
    ];
    # Read inside the container: don't persist the value in Podman metadata.
    entrypoint = "/bin/sh";
    cmd = [
      "-ec"
      ''
        p=$(cat /pepper)
        test "''${#p}" -eq 64
        case "$p" in *[!0-9a-f]*) exit 1 ;; esac
        export HBOX_AUTH_API_KEY_PEPPER="$p"
        exec /app/api
      ''
    ];
    environment = {
      HBOX_WEB_HOST = "unix?path=/socket/api.sock&mode=660&remove_existing=true";
      HBOX_DEMO = "false";
      HBOX_OPTIONS_ALLOW_REGISTRATION = "false";
      HBOX_OPTIONS_HOSTNAME = "https://${config.hostSpec.networking.dns.riverfall.homebox.domain}";
      HBOX_OPTIONS_ALLOW_ANALYTICS = "false";
      HBOX_OPTIONS_GITHUB_RELEASE_CHECK = "false";
      HBOX_SEARCH_DRIVER = "database";
    };
    volumes = [
      "/var/lib/homebox:/data"
      "/run/homebox-access/socket:/socket"
      "${config.sops.secrets.homebox_pepper.path}:/pepper:ro"
    ];
  };
}
