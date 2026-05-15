{ config, ... }:

{
  services.hermes-agent = {
    enable = true;
    addToSystemPackages = true;

    environmentFiles = [
      config.sops.secrets."hermes_env".path
    ];

    user = "hermes";
    group = "hermes";
    createUser = true;

    stateDir = "/var/lib/hermes";
    workingDirectory = "/var/lib/hermes/workspace";

    container.enable = false;

    backend.mode = "none";

    settings = {
      timezone = "Europe/Bucharest";

      kanban = {
        dispatch_in_gateway = true;
        dispatch_interval_seconds = 60;

        max_in_progress = 2;
        max_in_progress_per_profile = 1;

        auto_decompose = true;
        auto_promote_children = false;

        orchestrator_profile = "default";
      };

      cron.require_restart_safe_scope = true;

      webapp = {
        enabled = true;
        host = "127.0.0.1";
        port = 9120;
        public_url = "https://${config.hostSpec.networking.dns.riverfall.hermes.domain}";
      };
    };

    environment = {
      TZ = "Europe/Bucharest";
    };
  };
}
