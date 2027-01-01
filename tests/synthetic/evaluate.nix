# Import output functions only. Resolve follows from the projected public root.
target: negative:
let
  graph = builtins.fromJSON (builtins.readFile ./public.json);
  resolve =
    edge:
    if builtins.isString edge then
      edge
    else
      builtins.foldl' (
        id: name:
        let
          links = if id == "root" then graph.root else graph.nodes.${id}.inputs;
        in
        resolve links.${name}
      ) "root" edge;
  edges = builtins.mapAttrs (_: edge: nodes.${resolve edge});
  nodes = builtins.mapAttrs (
    _: node:
    let
      src = builtins.fetchTree {
        type = "path";
        inherit (node) path narHash;
      };
      inputs = edges node.inputs;
      outputs = (import (src + "/flake.nix")).outputs (inputs // { inherit self; });
      sourceInfo = src // {
        inherit (node) rev lastModified lastModifiedDate;
        shortRev = builtins.substring 0 7 node.rev;
      };
      self =
        outputs
        // sourceInfo
        // {
          inherit inputs outputs sourceInfo;
          _type = "flake";
        };
    in
    self
  ) graph.nodes;
in
assert !(builtins ? currentTime);
assert builtins.elem target [
  "DevDsk"
  "stonebark"
  "stonebark-hosts"
  "iso"
  "breezora"
];
(import ./with-input.nix) (edges graph.root) (
  checked:
  let
    inputs = checked // {
      inherit self;
    };
    outputs = (import ../../flake.nix).outputs inputs;
    self = outputs // {
      inherit inputs outputs;
      outPath = ../..;
    };
    home = outputs.homeConfigurations.DevDsk;
    stone = outputs.nixosConfigurations.stonebark.config;
    stoneHome = stone.home-manager.users.${checked.env-secrets.stonebark.username};
    stonePkgs = outputs.nixosConfigurations.stonebark.pkgs;
    retained = stone.system.extraDependencies;
    validationTools = import ../../tools/packages.nix {
      source = checked.nixpkgs.outPath;
      system = "x86_64-linux";
    };
    withBackup =
      enable:
      (outputs.nixosConfigurations.stonebark.extendModules {
        modules = [
          ({ lib, ... }: {
            services.stonebarkBackup.enable = lib.mkForce enable;
            services.stonebarkBackup.nightly = lib.mkForce false;
          })
        ];
      }).config;
    disabled = withBackup false;
    manual = withBackup true;
    backup = stone.services.restic.backups.stonebark;
    hasRestore =
      cfg: builtins.any (pkg: pkg.name or null == "stonebark-restore") cfg.environment.systemPackages;
    backupTimer = stone.systemd.timers.restic-backups-stonebark;
    actualService = stone.systemd.services.podman-actualBudget.serviceConfig;
    gateway = stone.systemd.services.hermes-agent;
    privateKey =
      name:
      let
        key = stone.sops.secrets.${name};
      in
      key.mode == "0400" && key.owner == "root" && key.path == "/run/secrets/${name}";
    cron = stone.systemd.services.nextcloud-cron;
    smtp = stone.sops.secrets.nextcloud_smtp_env;
    containers = stone.virtualisation.oci-containers.containers;
    timer = stone.systemd.timers.nextcloud-cron;
    gatus = stone.services.gatus;
    box = stone.virtualisation.oci-containers.containers.homebox;
    secret = stone.sops.secrets.homebox_pepper;
    unit = stone.systemd.services.gatus.serviceConfig;
    mac = outputs.darwinConfigurations.breezora.extendModules {
      modules = [
        ({ lib, config, ... }: {
          config.home-manager.sharedModules = [
            {
              home.username = lib.mkForce checked.env-secrets.breezora.username;
              home.homeDirectory = lib.mkForce config.hostSpec.home;
            }
          ];
          # Keep the declared list. The unfilled control gets no builder default.
          options.nix.buildMachines = lib.mkOption {
            type = lib.types.listOf (
              lib.types.submodule {
                config = lib.optionalAttrs (!negative) { hostName = lib.mkDefault "builder.example.invalid"; };
              }
            );
          };
        })
      ];
    };
    iso =
      (outputs.nixosConfigurations.iso.extendModules {
        modules = [
          # Replace the whole entry before merging can force currentTime or IFD.
          { environment.etc.isoBuildTime = checked.nixpkgs.lib.mkForce { text = "1970-01-01_00-00-00"; }; }
        ];
      }).config;
    compression = if negative then "zstd -Xcompression-level 4" else "zstd -Xcompression-level 3";
    drv =
      {
        DevDsk = home.activationPackage;
        stonebark = stone.system.build.toplevel;
        stonebark-hosts = stone.environment.etc.hosts.source;
        iso = iso.system.build.isoImage;
        breezora = mac.system;
      }
      .${target};
    inherit (home.config) programs;
    expected =
      if target == "breezora" then
        "aarch64-darwin"
      else if target == "DevDsk" && negative then
        "wrong-platform"
      else
        "x86_64-linux";
    tls = stone.services.nginx.virtualHosts."budget.example.invalid".forceSSL;
    budget = builtins.head (checked.nixpkgs.lib.splitString "\n" stone.networking.extraHosts);
    expectedBudget = "${if negative then "192.0.2.21" else "192.0.2.10"} budget.example.invalid";
  in
  assert
    if target == "DevDsk" then
      programs.tmux.enable
      && programs.tmux.prefix == "C-s"
      && programs.home-manager.enable
      && programs.direnv.nix-direnv.enable
    else if target == "breezora" then
      mac.config.hostSpec.hostName == "test-mac"
      && mac.config.hostSpec.home == "/Users/fixturemac"
      && mac.config.home-manager.useGlobalPkgs
      && builtins.length mac.config.nix.buildMachines == 1
      && (negative || (builtins.head mac.config.nix.buildMachines).hostName == "builder.example.invalid")
      && mac.config.nix.distributedBuilds
      && mac.config.system.stateVersion == 5
    else if target == "iso" then
      iso.services.qemuGuest.enable
      && builtins.elem 52222 iso.services.openssh.ports
      && iso.environment.etc.isoBuildTime.text == "1970-01-01_00-00-00"
      && (
        iso.isoImage.squashfsCompression == compression
        || throw "iso: expected ${compression}, got ${iso.isoImage.squashfsCompression}"
      )
    else if target == "stonebark-hosts" then
      stone.hostSpec.hostName == "test-node"
      && stone.networking.hostName == "test-node"
      && (budget == expectedBudget || throw "stonebark-hosts: expected ${expectedBudget}, got ${budget}")
      &&
        stone.networking.extraHosts == ''
          192.0.2.10 budget.example.invalid
          192.0.2.10 files.example.invalid
          192.0.2.10 agent.example.invalid
          192.0.2.10 homebox.example.invalid
        ''
    else
      stone.hostSpec.hostName == "test-node"
      && builtins.elem checked.nixpkgs.outPath retained
      && builtins.any (tool: tool.pname or null == "actionlint") validationTools
      && builtins.all (
        tool:
        builtins.elem tool.drvPath retained
        && builtins.all (name: builtins.elem tool.${name}.outPath retained) (
          tool.meta.outputsToInstall or tool.outputs
        )
      ) validationTools
      && builtins.elem stonePkgs.brave stoneHome.home.packages
      && builtins.elem stonePkgs.chatgpt stoneHome.home.packages
      && stoneHome.home.sessionVariables.BROWSER == "brave"
      &&
        stoneHome.xdg.configFile."gnome-mimeapps.list".text == ''
          [Default Applications]
          x-scheme-handler/http=brave-browser.desktop;
          x-scheme-handler/https=brave-browser.desktop;
          text/html=brave-browser.desktop;
          application/xhtml+xml=brave-browser.desktop;
        ''
      && stone.services.nginx.enable
      && builtins.any (pkg: pkg.name or null == "nc-occ") stone.environment.systemPackages
      && privateKey "nextcloud_smtp_env"
      && smtp.restartUnits == [ "podman-nextcloud.service" ]
      &&
        containers.nextcloud.environmentFiles == [
          stone.sops.secrets.nextcloud_env.path
          smtp.path
        ]
      && builtins.all (
        name: name == "nextcloud" || !(builtins.elem smtp.path containers.${name}.environmentFiles)
      ) (builtins.attrNames containers)
      && builtins.elem "timers.target" timer.wantedBy
      && timer.timerConfig.OnBootSec == "5min"
      && timer.timerConfig.OnUnitActiveSec == "5min"
      && cron.serviceConfig.Type == "oneshot"
      && builtins.elem "podman-nextcloud.service" cron.after
      && !(builtins.elem "podman-nextcloud.service" (cron.wants ++ cron.requires))
      && actualService.Restart == "on-failure"
      && (actualService.SuccessExitStatus or null) == "143"
      && (actualService.RestartForceExitStatus or null) == "143"
      && !(disabled.services.restic.backups ? stonebark)
      && !(disabled.sops.secrets ? restic_password)
      && !(disabled.sops.secrets ? restic_identity)
      && !(disabled.systemd.services ? restic-backups-stonebark)
      && !(disabled.systemd.timers ? restic-backups-stonebark)
      && manual.systemd.services ? restic-backups-stonebark
      && !(manual.systemd.timers ? restic-backups-stonebark)
      && hasRestore stone
      && hasRestore manual
      && !hasRestore disabled
      &&
        stone.systemd.services.podman-nextcloud.unitConfig.ConditionPathExists == [
          "|!/var/lib/nextcloud/.restore-pending"
          "|/run/stonebark-restore-testing"
        ]
      &&
        builtins.all
          (
            name:
            stone.systemd.services.${name}.unitConfig.ConditionPathExists
            == "!/var/lib/nextcloud/.restore-pending"
          )
          [
            "restic-backups-stonebark"
            "nextcloud-cron"
            "nextcloud-office"
          ]
      && stone.services.stonebarkBackup.enable
      && stone.services.stonebarkBackup.nightly
      && stone.time.timeZone == "Europe/Bucharest"
      && builtins.elem "timers.target" backupTimer.wantedBy
      && backupTimer.timerConfig.OnCalendar == "*-*-* 06:17:00"
      && !backupTimer.timerConfig.Persistent
      && stone.systemd.services.restic-backups-stonebark.wantedBy == [ ]
      && builtins.all (name: builtins.hasAttr name stone.systemd.services) [
        "podman-actualBudget"
        "podman-nextcloud"
        "podman-nextcloud-db"
        "podman-homebox"
        "hermes-agent"
        "restic-backups-stonebark"
      ]
      && !backup.initialize
      && backup.pruneOpts == [ ]
      && backup.passwordFile == "/run/secrets/restic_password"
      && backup.repository == "/srv/storage/backups/stonebark"
      && privateKey "restic_password"
      && privateKey "restic_identity"
      && gatus.enable
      && gatus.settings.web.address == "127.0.0.1"
      && !(builtins.elem gatus.settings.web.port stone.networking.firewall.allowedTCPPorts)
      && gatus.environmentFile == null
      && unit.DynamicUser
      && unit.NoNewPrivileges
      && unit.AmbientCapabilities == ""
      && unit.CapabilityBoundingSet == ""
      && stone.services.hermes-agent.enable
      && gateway.environment.HERMES_HOME == "/var/lib/hermes/.hermes"
      && gateway.serviceConfig.Restart == "always"
      && !(gateway.serviceConfig ? SuccessExitStatus)
      &&
        gateway.serviceConfig.ExecStop
        == "${stone.services.hermes-agent.package.hermesVenv}/bin/python3 -IB -m gateway.systemd_stop_mark"
      && (
        (import ./stonebark-hermes.nix) checked.nixpkgs.lib checked.env-secrets.hermes
        || throw "stonebark: unexpected Hermes stop, plugin or profile policy"
      )
      && stone.virtualisation.podman.enable
      &&
        box.image
        == "docker.io/sysadminsmedia/homebox@sha256:0d90e0ea77f582e774e0345892e2daac285c58b612dc380670a86f0648482978"
      && box.networks == [ "none" ]
      && box.ports == [ ]
      && !box.privileged
      && !box.capabilities.ALL
      && box.user == "65532:65532"
      && stone.users.users.homebox.uid == 65532
      && stone.users.groups.homebox.gid == 65532
      && box.environment.HBOX_WEB_HOST == "unix?path=/socket/api.sock&mode=660&remove_existing=true"
      && box.environment.HBOX_OPTIONS_ALLOW_REGISTRATION == "false"
      && box.environment.HBOX_OPTIONS_HOSTNAME == "https://homebox.example.invalid"
      && box.environment.HBOX_DEMO == "false"
      && box.environment.HBOX_SEARCH_DRIVER == "database"
      && box.environmentFiles == [ ]
      && !(box.environment ? HBOX_AUTH_API_KEY_PEPPER)
      && secret.mode == "0400"
      && secret.owner == "homebox"
      && secret.restartUnits == [ "podman-homebox.service" ]
      && stone.users.groups.homebox.members == [ ]
      && builtins.elem "homebox" stone.systemd.services.nginx.serviceConfig.SupplementaryGroups
      # The unit removes its own RuntimeDirectory on stop, not the socket gate.
      && stone.systemd.services.podman-homebox.serviceConfig.RuntimeDirectory == "homebox"
      && builtins.elem "d /run/homebox-access 0710 root homebox -" stone.systemd.tmpfiles.rules
      && builtins.elem "d /run/homebox-access/socket 0750 homebox homebox -" stone.systemd.tmpfiles.rules
      && builtins.elem "d /var/lib/homebox 0700 homebox homebox -" stone.systemd.tmpfiles.rules
      &&
        box.volumes == [
          "/var/lib/homebox:/data"
          "/run/homebox-access/socket:/socket"
          "${secret.path}:/pepper:ro"
        ]
      && (
        (import ./stonebark-services.nix) stone.services.nginx stone.virtualisation
        || throw "stonebark: inconsistent ingress or backend declarations"
      )
      && (
        tls == !negative
        || throw "stonebark: expected forceSSL=${builtins.toJSON (!negative)}, got ${builtins.toJSON tls}"
      );
  assert drv.type == "derivation";
  assert drv.system == expected || throw "${target}: expected ${expected}, got ${drv.system}";
  assert builtins.match "/nix/store/[^/]+[.]drv" drv.drvPath != null;
  {
    inherit target;
    inherit (drv) system drvPath;
  }
  // checked.nixpkgs.lib.optionalAttrs (target == "stonebark-hosts") {
    output = drv.outPath;
    inherit (outputs.nixosConfigurations.stonebark.pkgs) stdenvNoCC getent;
  }
)
