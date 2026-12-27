{ config, lib, ... }:
let
  inherit (config.hostSpec.networking.dns) riverfall;
  endpoint = name: site: path: conditions: {
    inherit name;
    url = "https://${site.domain}${path}";
    interval = "5m";
    client = {
      timeout = "10s";
      insecure = false;
      ignore-redirect = true;
    };
    ui = {
      hide-url = true;
      hide-hostname = true;
      hide-errors = true;
      dont-resolve-failed-conditions = true;
    };
    conditions = conditions ++ [ "[CERTIFICATE_EXPIRATION] > 336h" ];
  };
in
{
  services.gatus = {
    enable = true;
    openFirewall = false;
    settings = {
      web.address = "127.0.0.1";
      storage.type = "memory";
      endpoints = [
        (endpoint "Actual Budget" riverfall.actual "/health" [
          "[STATUS] == 200"
          "[BODY].status == UP"
        ])
        (endpoint "Nextcloud" riverfall.nextcloud "/status.php" [
          "[STATUS] == 200"
          "[BODY].installed == true"
          "[BODY].maintenance == false"
          "[BODY].needsDbUpgrade == false"
        ])
        # Only check the unauthenticated response; do not follow the login redirect.
        (endpoint "Hermes" riverfall.hermes "/" [ "[STATUS] == 302" ])
        (endpoint "Homebox" riverfall.homebox "/api/v1/status" [
          "[STATUS] == 200"
          "[BODY].health == true"
          "[BODY].demo == false"
          "[BODY].allowRegistration == false"
        ])
      ];
    };
  };

  # The upstream module grants raw sockets for ICMP; HTTPS doesn't need them.
  systemd.services.gatus.serviceConfig = {
    AmbientCapabilities = lib.mkForce "";
    CapabilityBoundingSet = lib.mkForce "";
  };
}
