{ config, pkgs, ... }:
{
  # The apps persist in Nextcloud's HTML volume. Don't run on every backup restart.
  systemd.services.nextcloud-office = {
    description = "Configure Nextcloud Office with built-in Collabora CODE";
    wantedBy = [ "multi-user.target" ];
    wants = [ "network-online.target" ];
    after = [
      "podman-nextcloud.service"
      "nginx.service"
      "network-online.target"
    ];
    environment.NEXTCLOUD_URL = "https://${config.hostSpec.networking.dns.riverfall.nextcloud.domain}";
    path = [
      pkgs.jq
      pkgs.podman
      pkgs.util-linux
    ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      TimeoutStartSec = "12min";
    };
    script = ''
      set -euo pipefail
      occ() {
        podman exec --user www-data --workdir /var/www/html nextcloud \
          php -d apc.enable_cli=1 -d memory_limit=512M occ "$@"
      }

      # Serialize with Cron and Restic; never start the container ourselves.
      exec 9</var/lib/nextcloud
      flock -w 120 9
      test ! -e /run/stonebark-nextcloud-cron.inflight
      for attempt in {1..30}; do
        if occ status --output=json 2>/dev/null | jq -e '
          .installed == true and .maintenance == false and .needsDbUpgrade == false
        ' >/dev/null; then break; fi
        if (( attempt == 30 )); then echo 'Nextcloud not ready' >&2; exit 1; fi
        sleep 2
      done

      # Match Office's auto-setup policy: don't replace an external server.
      check_server() {
        local current
        current=$(occ config:app:get richdocuments wopi_url --default-value=)
        case "$current" in
          ""|"$NEXTCLOUD_URL/custom_apps/richdocumentscode/proxy.php?req="|"$NEXTCLOUD_URL/apps/richdocumentscode/proxy.php?req=") ;;
          *) echo 'Another Office server is configured' >&2; exit 1 ;;
        esac
      }
      check_server

      # Nextcloud 35 downloads missing apps and skips those already enabled.
      occ app:enable richdocuments richdocumentscode --quiet || {
        echo 'Could not enable Nextcloud Office and built-in CODE' >&2
        exit 1
      }
      app=$(occ app:getpath richdocumentscode)
      case "$app" in
        /var/www/html/custom_apps/richdocumentscode|/var/www/html/apps/richdocumentscode) ;;
        *) echo 'Unexpected CODE installation path' >&2; exit 1 ;;
      esac
      url="$NEXTCLOUD_URL''${app#/var/www/html}/proxy.php?req="
      # CLI readiness doesn't imply that the built-in CODE proxy is reachable yet.
      max_attempts=10
      for ((attempt=1; attempt<=max_attempts; attempt++)); do
        if (( attempt > 1 )); then check_server; fi
        # Never forward URLs, response bodies or exception details to the journal.
        if output=$(occ richdocuments:activate-config --wopi-url="$url" --no-interaction --no-ansi 2>&1); then
          echo "Office activation succeeded ($attempt/$max_attempts)" >&2
          exit 0
        else
          rc=$?
        fi
        case "$output" in
          *'Failed to fetch discovery endpoint'*) stage=discovery ;;
          *'Failed to fetch capabilities endpoint'*) stage=capabilities ;;
          *'Failed to determine public URL'*) stage='public URL' ;;
          *) stage=activation ;;
        esac
        echo "Office $stage failed ($attempt/$max_attempts, exit $rc)" >&2
        if (( rc != 1 || attempt == max_attempts )); then
          echo 'Office activation stopped; check Podman, HTTPS reachability and built-in CODE' >&2
          exit "$rc"
        fi
        echo 'Retrying Office activation in 10 seconds' >&2
        sleep 10
      done
    '';
  };
}
