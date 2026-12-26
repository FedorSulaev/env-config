{
  config,
  inputs,
  lib,
  pkgs,
  ...
}:

let
  organization = inputs.env-secrets.hermes;

  inherit (organization)
    profiles
    common
    policy
    ;

  stateDir = "/var/lib/hermes";
  workingDirectory = "${stateDir}/workspace";

  yaml = pkgs.formats.yaml { };

  # Infrastructure settings owned by env-config.
  gatewaySettings = {
    gateway.multiplex_profiles = true;

    kanban = {
      dispatch_in_gateway = true;
      dispatch_interval_seconds = 60;

      max_in_progress = 2;
      max_in_progress_per_profile = 1;

      auto_decompose = false;
      auto_subscribe_on_create = true;

      orchestrator_profile = "";
    };

    webapp = {
      enabled = true;
      host = "127.0.0.1";
      port = 9120;

      public_url = "https://${config.hostSpec.networking.dns.riverfall.hermes.domain}";
    };
  };

  # Generate each profile's complete configuration.
  mkProfileConfig =
    profile:
    let
      settings = lib.recursiveUpdate (lib.recursiveUpdate common {
        agent.disabled_toolsets = profile.disabledTools or [ ];

        platform_toolsets = {
          cli = profile.tools;
          telegram = profile.tools;
        };
      }) (profile.settings or { });
    in
    # Keep update notices, but require manual review even for official plugins.
    settings
    // {
      plugins = (settings.plugins or { }) // {
        auto_apply = false;
      };
    };

  # Combine the role definition and common organizational policy.
  mkSoul = profile: builtins.readFile profile.soul + "\n\n---\n\n" + policy;

  # Metadata used by the agent roster and Kanban routing.
  mkProfileMetadata = profile: {
    inherit (profile) description;
    description_auto = false;
    display_name = profile.title;

    ui_meta."hermes-bots".title = profile.title;
  };

  defaultProfile = profiles.default;

  namedProfiles = lib.filterAttrs (name: _: name != "default") profiles;

  defaultSettings = mkProfileConfig defaultProfile;

  # Check each deny list before list replacement can hide a restriction.
  noKanban =
    names:
    builtins.isList names && lib.all (name: builtins.isString name && lib.trim name != "kanban") names;
  canDefaultCron =
    !(defaultSettings ? toolsets)
    && lib.all noKanban [
      (common.agent.disabled_toolsets or [ ])
      (defaultProfile.disabledTools or [ ])
      (defaultProfile.settings.agent.disabled_toolsets or [ ])
    ];

  # Leave legacy policy alone. Merge below any saved cron list, even an empty one.
  cronDefaults = lib.optionalAttrs canDefaultCron {
    platform_toolsets.cron = [
      "hermes-cron"
      "kanban"
    ];
  };

  defaultConfig = lib.recursiveUpdate (lib.recursiveUpdate cronDefaults defaultSettings) gatewaySettings;

  # Every named profile lives under HERMES_HOME/profiles/.
  profileFiles = lib.foldl' lib.recursiveUpdate { } (
    lib.mapAttrsToList (name: profile: {
      "profiles/${name}/config.yaml" = yaml.generate "hermes-${name}-config.yaml" (
        mkProfileConfig profile
      );

      "profiles/${name}/profile.yaml" = yaml.generate "hermes-${name}-profile.yaml" (
        mkProfileMetadata profile
      );

      "profiles/${name}/SOUL.md" = mkSoul profile;
    }) namedProfiles
  );

in
{
  services.hermes-agent = {
    enable = true;
    addToSystemPackages = true;

    user = "hermes";
    group = "hermes";
    createUser = true;

    inherit stateDir workingDirectory;

    container.enable = false;
    backend.mode = "none";

    environmentFiles = [
      config.sops.secrets."hermes_env".path
    ];

    environment.TZ = "Europe/Bucharest";

    # Replace the default configuration completely.
    # Unlike settings, this does not preserve obsolete keys.
    configFile = yaml.generate "hermes-default-config.yaml" defaultConfig;

    hermesHomeFiles = {
      "SOUL.md" = mkSoul defaultProfile;

      "profile.yaml" = yaml.generate "hermes-default-profile.yaml" (mkProfileMetadata defaultProfile);
    }
    // profileFiles;

    extraPackages = with pkgs; [
      git
      gh
      openssh
      nix
      nixfmt
      statix
      deadnix
      jq
      ripgrep
      just
    ];
  };
}
