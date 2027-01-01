# Import as a function, never resolve the root flake. Supply only public inputs.
publicInputs: consume:
let
  spec = import ./input/flake.nix;
  data = spec.outputs { self = fixture; };
  fixture = data // {
    outPath = ./input;
  };
  inherit (fixture)
    stonebark
    breezora
    iso
    networking
    ;
  isoModule = ../../hosts + "/${iso.hostName}/users/${iso.username}.nix";
  sopsFile = "${toString fixture}/sops/${stonebark.hostName}.enc.yaml";
  endpoint = name: target: {
    domain = "${name}.example.invalid";
    inherit target;
  };
  profile = {
    title = "Fixture";
    description = "Synthetic profile, not an agent.";
    soul = ./input/marker.txt;
    tools = [ ];
  };
  require = ok: message: ok || throw message;
in
assert require (!(publicInputs ? env-secrets)) "unexpected env-secrets input";
assert require (
  builtins.attrNames spec == [ "outputs" ]
  &&
    builtins.attrNames data == [
      "breezora"
      "fixtureId"
      "github"
      "hermes"
      "iso"
      "networking"
      "stonebark"
    ]
  && fixture.fixtureId == "synthetic-v1"
) "invalid synthetic source";
assert require (
  stonebark == {
    hostName = "test-node";
    username = "fixturelinux";
    authorizedKeys = [ ];
    hashedPassword = "!";
    rootHashedPassword = "!";
  }
  &&
    breezora == {
      hostName = "test-mac";
      username = "fixturemac";
    }
  &&
    iso == {
      hostName = "iso";
      username = "isouser";
      hashedPassword = "!";
    }
  && builtins.pathExists isoModule
  && fixture.github == { }
) "invalid synthetic metadata";
assert require (
  networking == {
    ports.tcp.ssh = 52222;
    hosts.stonebark = {
      address = "192.0.2.10";
      prefixLength = 24;
      gatewayAddress = "192.0.2.1";
      nameservers = [ "192.0.2.53" ];
    };
    dns = {
      email = "nobody@example.invalid";
      riverfall = {
        actual = endpoint "budget" "127.0.0.1:18081";
        nextcloud = endpoint "files" "127.0.0.1:18082";
        hermes = endpoint "agent" "192.0.2.23:8080";
        homebox.domain = "homebox.example.invalid";
      };
    };
  }
  && builtins.isInt networking.ports.tcp.ssh
  && builtins.isInt networking.hosts.stonebark.prefixLength
) "invalid synthetic network";
assert require (
  builtins.fromJSON (builtins.readFile sopsFile) == {
    ddns_env = "INERT";
    nextcloud_env = "INERT";
    nextcloud_smtp_env = "INERT";
    homebox_pepper = "INERT";
    restic_password = "INERT";
    restic_identity = "INERT";
    hermes_env = "INERT";
  }
) "invalid synthetic SOPS";
assert require (
  fixture.hermes == {
    common.agent.max_turns = 1;
    policy = "Test policy only.";
    profiles = {
      default = profile;
      sample = profile // {
        title = "Sample";
        disabledTools = [ "fixture-disabled" ];
        settings.agent.max_turns = 2;
      };
    };
  }
  && builtins.isInt fixture.hermes.common.agent.max_turns
  && builtins.isInt fixture.hermes.profiles.sample.settings.agent.max_turns
  && builtins.readFile profile.soul == "synthetic-v1\n"
) "invalid synthetic profile";
consume (publicInputs // { env-secrets = fixture; })
