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

      model = {
        provider = "openai-codex";
        default = "gpt-6.3-astra";
        openai_runtime = "auto";
      };

      agent = {
        max_turns = 40;

        disabled_toolsets = [
          "terminal"
          "code_execution"
          "file"
          "browser"
          "computer_use"
          "cronjob"
        ];
      };

      platform_toolsets = {
        cli = [
          "memory"
          "skills"
          "kanban"
          "clarity"
        ];

        telegram = [
          "memory"
          "skills"
          "kanban"
          "clarity"
        ];
      };

      terminal = {
        backend = "local";
        timeout = 120;
        cwd = "/var/lib/hermes/workspace";
      };

      memory = {
        memory_enabled = true;
        user_profile_enabled = true;
        write_approval = true;
      };

      skills.write_approval = true;

      approvals = {
        mode = "manual";
        cron_mode = "deny";
        single_query_mode = "deny";
        unattended_mode = "deny";
      };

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

    hermesHomeFiles = {
      "SOUL.md" = builtins.readFile ./agents/coordinator.md;
    };

    documents = {
      "AGENTS.md" = builtins.readFile ./agents/common.md;
    };

    environment = {
      TZ = "Europe/Bucharest";
    };
  };
}
