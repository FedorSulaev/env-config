{
  # Local test data only. No declared inputs, imports or lock file.
  outputs =
    _:
    let
      profile = {
        title = "Fixture";
        description = "Synthetic profile, not an agent.";
        soul = ./marker.txt;
        tools = [ ];
      };
    in
    {
      fixtureId = "synthetic-v1";
      stonebark = {
        hostName = "test-node";
        username = "fixturelinux";
        authorizedKeys = [ ];
        hashedPassword = "!";
        rootHashedPassword = "!";
      };
      breezora = {
        hostName = "test-mac";
        username = "fixturemac";
      };
      # These select a public module by path, not a personal identity.
      iso = {
        hostName = "iso";
        username = "isouser";
        hashedPassword = "!";
      };
      github = { };
      networking = {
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
            actual = {
              domain = "budget.example.invalid";
              target = "127.0.0.1:18081";
            };
            nextcloud = {
              domain = "files.example.invalid";
              target = "127.0.0.1:18082";
            };
            hermes = {
              domain = "agent.example.invalid";
              target = "192.0.2.23:8080";
            };
            homebox.domain = "homebox.example.invalid";
          };
        };
      };
      hermes = {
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
      };
    };
}
