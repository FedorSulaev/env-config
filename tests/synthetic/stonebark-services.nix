# Check declared wiring, not whether the backends are reachable or ready.
virtualisation:
let
  inherit (virtualisation.oci-containers.containers) nextcloud nextcloud-db nextcloud-redis;
  inherit (nextcloud) environment dependsOn;
in
virtualisation.podman.defaultNetwork.settings.dns_enabled
&& (nextcloud-db.ports or [ ]) == [ ]
&& (nextcloud-redis.ports or [ ]) == [ ]
&& environment.POSTGRES_HOST == "nextcloud-db"
&& environment.REDIS_HOST == "nextcloud-redis"
&& builtins.elem environment.POSTGRES_HOST dependsOn
&& builtins.elem environment.REDIS_HOST dependsOn
&& environment.POSTGRES_DB != ""
&& environment.POSTGRES_DB == nextcloud-db.environment.POSTGRES_DB
