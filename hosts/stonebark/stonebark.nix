{
  inputs,
  lib,
  config,
  pkgs,
  ...
}:
let
  inherit (config.hostSpec.networking.dns) riverfall;
  # A bare port in a Podman publication would bind all host interfaces.
  loopbackTarget =
    target:
    let
      port = builtins.match "127[.]0[.]0[.]1:([1-9][0-9]{0,4})" target;
    in
    if port != null && builtins.fromJSON (builtins.head port) <= 65535 then
      target
    else
      throw "Stonebark: expected an IPv4 loopback endpoint with a valid TCP port";
  actualBackend = loopbackTarget riverfall.actual.target;
  nextcloudBackend = loopbackTarget riverfall.nextcloud.target;
  # Only interpolate a DNS name into the single-quoted PHP literal.
  nextcloudDomain =
    if builtins.match "[A-Za-z0-9-]+([.][A-Za-z0-9-]+)*" riverfall.nextcloud.domain != null then
      riverfall.nextcloud.domain
    else
      throw "Stonebark: expected a Nextcloud hostname";
  # Nextcloud 35 compares against the string 'true'. Its recursive config merge
  # keeps old group entries under []; null selects the provider's empty defaults.
  nextcloudDefaults = builtins.toFile "stonebark.config.php" ''
    <?php
    $CONFIG = [
        'maintenance_window_start' => 22,
        'default_phone_region' => 'RO',
        'overwrite.cli.url' => 'https://${nextcloudDomain}',
        'twofactor_enforced' => 'true',
        'twofactor_enforced_groups' => null,
        'twofactor_enforced_excluded_groups' => null,
    ];
  '';
in
{
  imports = [
    ../../common/utility/host-spec.nix

    # ===== Hardware =====
    ./hardware-configuration.nix
    ./libvirt/pools.nix
    inputs.hardware.nixosModules.common-cpu-amd
    inputs.hardware.nixosModules.common-pc-ssd
  ];

  hostSpec = {
    inherit (inputs.env-secrets.stonebark)
      hostName
      username
      authorizedKeys
      hashedPassword
      rootHashedPassword
      ;
    inherit (inputs.env-secrets) networking;
  };

  sops = {
    defaultSopsFile = "${
      builtins.toString inputs.env-secrets + "/sops"
    }/${config.hostSpec.hostName}.enc.yaml";
    age.sshKeyPaths = [ "/etc/ssh/ssh_host_ed25519_key" ];
    secrets = {
      "ddns_env" = { };
      "nextcloud_env" = { };
      "nextcloud_smtp_env" = {
        owner = "root";
        mode = "0400";
        restartUnits = [ "podman-nextcloud.service" ];
      };
      "hermes_env" = {
        restartUnits = [ "hermes-agent.service" ];
      };
    };
  };

  boot = {
    kernel.sysctl."vm.swappiness" = 10;
    kernelParams = [
      "nvidia-drm.modeset=1"
    ];
    loader = {
      systemd-boot = {
        enable = true;
        configurationLimit = 2;
      };
      efi.canTouchEfiVariables = true;
    };
    blacklistedKernelModules = [
      "nouveau"
    ];
    initrd.kernelModules = [ "nvidia" ];
    kernelModules = [ "nvidia" ];
  };

  hardware = {
    graphics = {
      enable = true;
      enable32Bit = true;
    };
    nvidia = {
      modesetting.enable = true;
      powerManagement.enable = true;
      open = false;
    };
    enableRedistributableFirmware = true;
  };

  services = {
    openssh = {
      enable = true;
      settings = {
        PasswordAuthentication = false;
        PermitRootLogin = "no";
        PubkeyAuthentication = true;
      };
    };
    resolved.settings.Resolve.LLMNR = "false";
    xserver = {
      enable = true;
      videoDrivers = [ "nvidia" ];
    };
    displayManager.gdm.enable = true;
    desktopManager.gnome = {
      enable = true;
    };
    nginx = {
      enable = true;
      recommendedGzipSettings = true;
      recommendedOptimisation = true;
      recommendedProxySettings = false;
      recommendedTlsSettings = true;
      virtualHosts = {
        "_" = {
          default = true;
          locations."/" = {
            return = "444";
          };
        };
        "${config.hostSpec.networking.dns.riverfall.actual.domain}" = {
          enableACME = true;
          forceSSL = true;
          locations."/" = {
            proxyPass = "http://${actualBackend}";
            proxyWebsockets = true;
            extraConfig = ''
              proxy_set_header Host $host;
              proxy_set_header X-Real-IP $remote_addr;
              proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
              proxy_set_header X-Forwarded-Proto https;
            '';
          };
        };
        "${config.hostSpec.networking.dns.riverfall.nextcloud.domain}" = {
          enableACME = true;
          forceSSL = true;
          # forceSSL renders the HTTP redirect separately. Cover local DAV and errors too.
          extraConfig = ''
            proxy_hide_header Strict-Transport-Security;
            add_header Strict-Transport-Security "max-age=15552000" always;
          '';
          locations = {
            # Apache sees an HTTP upstream; keep DAV discovery on HTTPS at the edge.
            "= /.well-known/caldav".return = "301 https://$server_name/remote.php/dav/";
            "= /.well-known/carddav".return = "301 https://$server_name/remote.php/dav/";
            "/" = {
              proxyPass = "http://${nextcloudBackend}";
              proxyWebsockets = false;
              extraConfig = ''
                proxy_http_version 1.1;
                proxy_set_header Connection "";

                proxy_set_header Host $host;
                proxy_set_header X-Forwarded-Host $host;
                proxy_set_header X-Forwarded-Proto https;
                proxy_set_header X-Forwarded-Port 443;

                proxy_set_header X-Real-IP $remote_addr;
                proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
              '';
            };
          };
        };
        "${config.hostSpec.networking.dns.riverfall.hermes.domain}" = {
          enableACME = true;
          forceSSL = true;
          locations."/" = {
            proxyPass = "http://${config.hostSpec.networking.dns.riverfall.hermes.target}";
            proxyWebsockets = true;
            extraConfig = ''
              proxy_set_header Host $host;
              proxy_set_header X-Real-IP $remote_addr;
              proxy_set_header X-Forwarded-For $remote_addr;
              proxy_set_header X-Forwarded-Host $host;
              proxy_set_header X-Forwarded-Proto https;
              proxy_set_header X-Forwarded-Port 443;

              proxy_read_timeout 3600s;
              proxy_send_timeout 3600s;
              proxy_buffering off;

              allow 127.0.0.1;
              allow ::1;
              allow 192.168.0.0/24;
              deny all;
            '';
          };
        };
        "${riverfall.homebox.domain}" = {
          enableACME = true;
          forceSSL = true;
          # Registration is only for a separate, unproxied first-run socket.
          locations."= /api/v1/users/register".return = "403";
          locations."/" = {
            proxyPass = "http://unix:/run/homebox-access/socket/api.sock";
            proxyWebsockets = false;
            extraConfig = ''
              allow 127.0.0.1;
              allow ::1;
              allow 192.168.0.0/24;
              deny all;

              client_max_body_size 10m;
              proxy_cookie_flags ~ secure;
              proxy_set_header Host $host;
              proxy_set_header X-Real-IP $remote_addr;
              proxy_set_header X-Forwarded-For $remote_addr;
              proxy_set_header X-Forwarded-Host $host;
              proxy_set_header X-Forwarded-Proto https;
              proxy_set_header X-Forwarded-Port 443;
            '';
          };
        };
        "obsistant.com" = {
          enableACME = true;
          forceSSL = true;

          locations."/" = {
            return = "404";
          };
        };
      };
    };
  };

  security.acme = {
    acceptTerms = true;
    defaults = {
      email = config.hostSpec.networking.dns.email;
      server = "https://acme-v02.api.letsencrypt.org/directory";
    };
  };

  networking = {
    networkmanager.enable = lib.mkForce false;
    hostName = config.hostSpec.hostName;
    useDHCP = false;
    useNetworkd = true;
    firewall.allowedTCPPorts = [
      80
      443
    ];
    extraHosts =
      let
        stonebarkIp = config.hostSpec.networking.hosts.stonebark.address;
      in
      ''
        ${stonebarkIp} ${config.hostSpec.networking.dns.riverfall.actual.domain}
        ${stonebarkIp} ${config.hostSpec.networking.dns.riverfall.nextcloud.domain}
        ${stonebarkIp} ${config.hostSpec.networking.dns.riverfall.hermes.domain}
        ${stonebarkIp} ${riverfall.homebox.domain}
      '';
  };

  systemd = {
    network = {
      enable = true;
      netdevs.br0 = {
        enable = true;
        netdevConfig = {
          Kind = "bridge";
          Name = "br0";
        };
      };
      networks = {
        br0-lan = {
          enable = true;
          matchConfig = {
            Name = [ "br0" ];
          };
          networkConfig = {
            Bridge = "br0";
          };
        };

        br0-lan-bridge = {
          enable = true;
          matchConfig = {
            Name = "br0";
          };

          networkConfig = {
            DHCP = "no";
            Address = [
              "${config.hostSpec.networking.hosts.stonebark.address}/${toString config.hostSpec.networking.hosts.stonebark.prefixLength}"
            ];
            DNS = config.hostSpec.networking.hosts.stonebark.nameservers;
          };

          routes = [
            {
              Destination = " 0.0.0.0/0 ";
              Gateway = config.hostSpec.networking.hosts.stonebark.gatewayAddress;
            }
          ];
        };

        enp5s0 = {
          matchConfig = {
            Name = "enp5s0";
          };

          networkConfig = {
            Bridge = "br0";
            DHCP = "no";
            DNS = config.hostSpec.networking.hosts.stonebark.nameservers;
          };
        };
      };
    };
    services = {
      # Actual's container reports SIGTERM as exit 143. Allow an explicit stop
      # to reach inactive, but still recover from the same exit outside a stop.
      podman-actualBudget.serviceConfig = {
        SuccessExitStatus = "143";
        RestartForceExitStatus = "143";
      };

      # A nested bind would make an empty config/ look initialized to the entrypoint.
      # Refuse bootstrap or masking existing content; allow an empty mount stub.
      podman-nextcloud.unitConfig = {
        AssertFileNotEmpty = [
          "/var/lib/nextcloud/html/version.php"
          "/var/lib/nextcloud/html/config/config.php"
          "!/var/lib/nextcloud/html/config/stonebark.config.php"
        ];
        AssertPathIsSymbolicLink = [
          "!/var/lib/nextcloud/html"
          "!/var/lib/nextcloud/html/config"
          "!/var/lib/nextcloud/html/config/stonebark.config.php"
        ];
      };
      update-ddns = {
        description = "DDNS Update";
        wantedBy = [ "multi-user.target" ];
        after = [ "network-online.target" ];
        wants = [ "network-online.target" ];

        serviceConfig = {
          Type = "oneshot";
          EnvironmentFile = config.sops.secrets."ddns_env".path;
          StateDirectory = "update-ddns";
          ReadWritePaths = [ "/var/lib/update-ddns" ];
          NoNewPrivileges = true;
          PrivateTmp = true;
          ProtectSystem = "strict";
          ProtectHome = true;
        };

        script = ''
          set -euo pipefail

          LAST="/var/lib/update-ddns/last_ip"

          IP="$(${pkgs.curl}/bin/curl -sS \
            -H "Content-Type: application/json" \
            -d "{\"apikey\":\"''${API_KEY}\",\"secretapikey\":\"''${SECRET_API_KEY}\"}" \
            "https://api.porkbun.com/api/json/v3/ping" | ${pkgs.jq}/bin/jq -r '.yourIp')"

          if [ -z "$IP" ] || [ "$IP" = "null" ]; then
            echo "Failed to obtain public IP from ping"
            exit 1
          fi

          if [ -f "$LAST" ] && [ "$(cat "$LAST")" = "$IP" ]; then
            echo "IP unchanged ($IP), skipping"
            exit 0
          fi

          ZONE="''${ZONE}"

          RECORDS_JSON="$(${pkgs.curl}/bin/curl -sS \
            -H "Content-Type: application/json" \
            -d "{\"apikey\":\"''${API_KEY}\",\"secretapikey\":\"''${SECRET_API_KEY}\"}" \
            "https://api.porkbun.com/api/json/v3/dns/retrieve/$ZONE")"
          echo "A records returned for $ZONE:"
          echo "$RECORDS_JSON" | ${pkgs.jq}/bin/jq -r \
            '.records[] | select(.type=="A") | "\(.id)\t\(.name)\t\(.content)\tTTL=\(.ttl)"'


          if [ "$(echo "$RECORDS_JSON" | ${pkgs.jq}/bin/jq -r '.status')" != "SUCCESS" ]; then
            echo "DNS retrieve failed: $RECORDS_JSON"
            exit 1
          fi

          APEX_ID="$(echo "$RECORDS_JSON" | ${pkgs.jq}/bin/jq -r --arg z "$ZONE" '
            .records[]
            | select(.type=="A")
            | select(
              (.name | rtrimstr(".")) == $z
              or (.name | rtrimstr(".")) == ($z + "." + $z)
            )
            | .id
          ' | head -n1)"

          APEX_NAME="$(echo "$RECORDS_JSON" | ${pkgs.jq}/bin/jq -r --arg z "$ZONE" '
            .records[]
            | select(.type=="A")
            | select(
              (.name | rtrimstr(".")) == $z
              or (.name | rtrimstr(".")) == ($z + "." + $z)
            )
            | .name
          ' | head -n1)"

          if [ -z "$APEX_ID" ] || [ -z "$APEX_NAME" ] || [ "$APEX_ID" = "null" ] || [ "$APEX_NAME" = "null" ]; then
            echo "Could not find apex A record for $ZONE"
            exit 1
          fi

          UPDATE_JSON="$(${pkgs.curl}/bin/curl -sS -H "Content-Type: application/json" \
            -d "{\"apikey\":\"''${API_KEY}\",\"secretapikey\":\"''${SECRET_API_KEY}\",\"name\":\"$APEX_NAME\",\"type\":\"A\",\"content\":\"$IP\",\"ttl\":\"600\"}" \
          "https://api.porkbun.com/api/json/v3/dns/edit/$ZONE/$APEX_ID")"


          if [ "$(echo "$UPDATE_JSON" | ${pkgs.jq}/bin/jq -r '.status')" != "SUCCESS" ]; then
            echo "DNS edit failed: $UPDATE_JSON"
            exit 1
          fi

          echo "$IP" > "$LAST"
          echo "Updated $APEX_NAME -> $IP"
        '';
      };
    };
    timers.update-ddns = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnBootSec = "2min";
        OnUnitActiveSec = "10min";
        RandomizedDelaySec = "60s";
        Persistent = true;
      };
    };
  };

  users = {
    users.${config.hostSpec.username} = {
      isNormalUser = true;
      name = config.hostSpec.username;
      home = config.hostSpec.home;
      extraGroups = [
        "wheel"
        "libvirtd"
        "kvm"
        "video"
        "input"
      ];
      openssh.authorizedKeys.keys = config.hostSpec.authorizedKeys;
      hashedPassword = config.hostSpec.hashedPassword;
    };
    users.root = {
      hashedPassword = config.hostSpec.rootHashedPassword;
    };
    extraGroups.libvrtd.members = [ config.hostSpec.username ];
  };

  nix.settings = {
    trusted-users = [
      "root"
      config.hostSpec.username
    ];
    experimental-features = [
      "nix-command"
      "flakes"
    ];
  };

  time.timeZone = "Europe/Bucharest";

  environment.systemPackages = with pkgs; [
    git
    vim
    cloud-utils
    pciutils
    usbutils
    dmidecode
    openssl
    jq
    ripgrep
    dig
    (writeShellScriptBin "nc-occ" ''
      exec ${config.security.wrapperDir}/sudo -- ${pkgs.podman}/bin/podman exec \
        --user www-data --workdir /var/www/html nextcloud \
        php -d apc.enable_cli=1 -d memory_limit=512M occ "$@"
    '')
  ];

  programs = {
    hyprland = {
      enable = true;
      xwayland.enable = true;
    };
    zsh.enable = true;
    dconf.enable = true;
  };

  virtualisation = {
    libvirt = {
      enable = true;
      verbose = true;
      connections."qemu:///system" = { };
    };
    libvirtd = {
      enable = true;
      onBoot = "start";
      onShutdown = "shutdown";
      qemu = {
        swtpm.enable = true; # virtual TPM for Windows/modern OS
      };
      allowedBridges = [ "br0" ];
    };
    containers.enable = true;
    podman = {
      enable = true;
      # Create a `docker` alias for podman, to use it as a drop-in replacement
      dockerCompat = true;
      # Required for containers under podman-compose to be able to talk to each other.
      defaultNetwork.settings.dns_enabled = true;
      autoPrune = {
        enable = true;
        dates = "weekly";
        flags = [
          "--filter=until=24h"
          "--filter=label!=important"
        ];
      };
    };
    oci-containers.backend = "podman";
    oci-containers.containers = {
      actualBudget = {
        image = "docker.io/actualbudget/actual-server@sha256:85fa37b0cd2f5730ad2554210557f31fc650463c415c7bf95303944ed711f7bb";
        autoStart = true;
        environment = {
          # Environment variables for the Actual Server
          # ACTUAL_HTTPS_KEY = "/data/selfhost.key";
          # ACTUAL_HTTPS_CERT = "/data/selfhost.crt";
          # Uncomment and customize additional options if needed
          # ACTUAL_PORT = "5006";
          # ACTUAL_UPLOAD_FILE_SYNC_SIZE_LIMIT_MB = "20";
          # ACTUAL_UPLOAD_SYNC_ENCRYPTED_FILE_SYNC_SIZE_LIMIT_MB = "50";
          # ACTUAL_UPLOAD_FILE_SIZE_LIMIT_MB = "20";
        };
        ports = [ "${actualBackend}:5006" ];
        volumes = [
          "/var/lib/actualbudget:/data"
        ];
      };

      nextcloud-db = {
        image = "docker.io/library/postgres@sha256:5a6fcbc5d93831991d2386fa634509b3c49a1ac5ffb70c13c2322840f821d7e7";
        autoStart = true;
        environment = {
          POSTGRES_DB = "nextcloud";
        };
        environmentFiles = [ config.sops.secrets."nextcloud_env".path ];
        volumes = [
          "/var/lib/nextcloud/postgres:/var/lib/postgresql/data"
        ];
      };

      nextcloud-redis = {
        image = "docker.io/library/redis@sha256:b1addbe72465a718643cff9e60a58e6df1841e29d6d7d60c9a85d8d72f08d1a7";
        autoStart = true;
        cmd = [
          "redis-server"
          "--save"
          ""
          "--appendonly"
          "no"
        ];
      };

      nextcloud = {
        image = "docker.io/library/nextcloud@sha256:83198f8963964ecc32e373af91b18f3b19600c51afd9d3ec908d52099c22def8";
        autoStart = true;
        dependsOn = [
          "nextcloud-db"
          "nextcloud-redis"
        ];
        environment = {
          POSTGRES_HOST = "nextcloud-db";
          POSTGRES_DB = "nextcloud";
          REDIS_HOST = "nextcloud-redis";
          SMTP_HOST = "mail.smtp2go.com";
          SMTP_PORT = "465";
          SMTP_SECURE = "ssl";
          SMTP_AUTHTYPE = "LOGIN";
          MAIL_FROM_ADDRESS = "nextcloud";
        };
        environmentFiles = [
          config.sops.secrets."nextcloud_env".path
          config.sops.secrets."nextcloud_smtp_env".path
        ];
        ports = [ "${nextcloudBackend}:80" ];
        volumes = [
          "/var/lib/nextcloud/html:/var/www/html"
          "${nextcloudDefaults}:/var/www/html/config/stonebark.config.php:ro"
        ];
      };
    };
  };

  systemd.tmpfiles.rules = [
    "d /var/lib/actualbudget 0750 1000 1000 -"
    "d /var/lib/nextcloud 0750 root root -"
    "d /var/lib/nextcloud/html 0750 33 33 -"
    "d /var/lib/nextcloud/postgres 0700 70 70 -"
  ];

  system.stateVersion = "26.05";
}
