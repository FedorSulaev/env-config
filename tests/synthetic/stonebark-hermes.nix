# Inspect the values passed to the YAML writer, without reading a derivation.
lib: fixture:
let
  render =
    hermes:
    (import ../../hosts/stonebark/hermes.nix {
      inherit lib;
      inputs.env-secrets = { inherit hermes; };
      config.hostSpec.networking.dns.riverfall.hermes.domain = "agent.example.invalid";
      pkgs.formats.yaml = _: { generate = _: settings: settings; };
    }).services.hermes-agent;
  check =
    hermes: expected:
    let
      service = render hermes;
      primary = service.configFile;
      named = service.hermesHomeFiles."profiles/sample/config.yaml";
    in
    primary.plugins == expected
    && named.plugins == expected
    &&
      named.platform_toolsets == {
        cli = [ ];
        telegram = [ ];
      }
    &&
      primary.platform_toolsets == named.platform_toolsets
      // {
        cron = [
          "hermes-cron"
          "kanban"
        ];
      }
    && primary.agent.disabled_toolsets == [ ]
    && named.agent.disabled_toolsets == [ "fixture-disabled" ]
    && named.agent.max_turns == 2
    && primary.gateway.multiplex_profiles
    && primary.webapp.host == "127.0.0.1";
  cronFor =
    overrides:
    (render (lib.recursiveUpdate fixture overrides)).configFile.platform_toolsets.cron or null;
  restricted = [
    "file"
    "no_mcp"
  ];
  conflicting = lib.recursiveUpdate fixture {
    common.plugins = {
      auto_apply = true;
      auto_update_check_hours = 48;
    };
    profiles.sample.settings.plugins.auto_apply = true;
  };
in
check fixture { auto_apply = false; }
&& cronFor { common.platform_toolsets.cron = restricted; } == restricted
&&
  cronFor {
    common.platform_toolsets.cron = restricted;
    profiles.default.settings.platform_toolsets.cron = [ ];
  } == [ ]
&& cronFor { common.toolsets = [ "kanban" ]; } == null
&&
  cronFor {
    common.toolsets = [
      "x_search"
      "no_mcp"
    ];
  } == null
&& cronFor { profiles.default.settings.agent.disabled_toolsets = [ " kanban " ]; } == null
&& cronFor { profiles.default.disabledTools = [ "kanban" ]; } == null
&& cronFor { common.agent.disabled_toolsets = [ "kanban" ]; } == null
&& check conflicting {
  auto_apply = false;
  auto_update_check_hours = 48;
}
