# Inspect the values passed to the YAML writer, without reading a derivation.
lib: fixture:
let
  moduleFor =
    hermes:
    import ../../hosts/stonebark/hermes.nix {
      inherit lib;
      inputs.env-secrets = { inherit hermes; };
      config.hostSpec.networking.dns.riverfall.hermes.domain = "agent.example.invalid";
      config.services.hermes-agent.package.hermesVenv = "/fixture/hermes-env";
      pkgs.formats.yaml = _: { generate = _: settings: settings; };
    };
  render = hermes: (moduleFor hermes).services.hermes-agent;
  bindings =
    hermes: (moduleFor hermes).systemd.services.hermes-agent.serviceConfig.BindReadOnlyPaths or [ ];
  withTechnology = fixture // {
    profiles = fixture.profiles // {
      technology = fixture.profiles.sample;
    };
  };
  check =
    hermes: expected:
    let
      service = render hermes;
      unit = (moduleFor hermes).systemd.services.hermes-agent.serviceConfig;
      primary = service.configFile;
      named = service.hermesHomeFiles."profiles/sample/config.yaml";
    in
    (unit.ExecStop or null) == "/fixture/hermes-env/bin/python3 -IB -m gateway.systemd_stop_mark"
    && primary.plugins == expected
    && named.plugins == expected
    &&
      primary.platform_toolsets == {
        cli = [ ];
        telegram = [ ];
      }
    && named.platform_toolsets == primary.platform_toolsets
    && primary.agent.disabled_toolsets == [ ]
    && named.agent.disabled_toolsets == [ "fixture-disabled" ]
    && named.agent.max_turns == 2
    && primary.gateway.multiplex_profiles
    && primary.webapp.host == "127.0.0.1";
  scheduled = render (
    lib.recursiveUpdate fixture {
      common.platform_toolsets.cron = [ "web" ];
      profiles = {
        default = {
          tools = [ "file" ];
          settings.platform_toolsets.cron = [ "skills" ];
        };
        sample.tools = [ "memory" ];
      };
    }
  );
  cleared = render (
    lib.recursiveUpdate fixture {
      common.platform_toolsets.cron = [ "web" ];
      profiles.sample.settings.platform_toolsets.cron = [ ];
    }
  );
  conflicting = lib.recursiveUpdate fixture {
    common.plugins = {
      auto_apply = true;
      auto_update_check_hours = 48;
    };
    profiles.sample.settings.plugins.auto_apply = true;
  };
in
check fixture { auto_apply = false; }
&& bindings fixture == [ ]
&&
  bindings withTechnology == [
    "-/var/lib/hermes/home/.config/gh:/var/lib/hermes/.hermes/profiles/technology/gh"
  ]
&& (render withTechnology).environment == { TZ = "Europe/Bucharest"; }
&&
  scheduled.configFile.platform_toolsets == {
    cli = [ "file" ];
    telegram = [ "file" ];
    cron = [ "skills" ];
  }
&&
  scheduled.hermesHomeFiles."profiles/sample/config.yaml".platform_toolsets == {
    cli = [ "memory" ];
    telegram = [ "memory" ];
    cron = [ "web" ];
  }
&& cleared.configFile.platform_toolsets.cron == [ "web" ]
&& cleared.hermesHomeFiles."profiles/sample/config.yaml".platform_toolsets.cron == [ ]
&& check conflicting {
  auto_apply = false;
  auto_update_check_hours = 48;
}
