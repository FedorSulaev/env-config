# Check declared wiring, not whether the backends are reachable or ready.
nginx: virtualisation:
let
  inherit (virtualisation.oci-containers.containers)
    actualBudget
    nextcloud
    nextcloud-db
    nextcloud-redis
    ;
  inherit (nextcloud) environment dependsOn;
  defaults = builtins.toFile "stonebark.config.php" ''
    <?php
    $CONFIG = [
        'maintenance_window_start' => 22,
        'default_phone_region' => 'RO',
        'overwrite.cli.url' => 'https://files.example.invalid',
        'twofactor_enforced' => 'true',
        'twofactor_enforced_groups' => null,
        'twofactor_enforced_excluded_groups' => null,
    ];
  '';
  hosts = nginx.virtualHosts;
  files = hosts."files.example.invalid";
  davRedirect =
    protocol:
    let
      location = files.locations."= /.well-known/${protocol}" or { };
    in
    (location.return or null) == "301 https://$server_name/remote.php/dav/"
    && (location.extraConfig or "") == "";
  proxy =
    name: upstream: websockets: directives:
    let
      host = hosts."${name}.example.invalid";
      root = host.locations."/";
    in
    host.forceSSL
    && host.enableACME
    && root.proxyPass == "http://${upstream}"
    && root.proxyWebsockets == websockets
    # Match the entire block: a preceding allow can defeat a trailing deny.
    && root.extraConfig == directives;
in
nginx.enable
&& nginx.recommendedTlsSettings
&& !nginx.recommendedProxySettings
&& hosts."_".default
&& hosts."_".locations."/".return == "444"
&& proxy "budget" "127.0.0.1:18081" true ''
  proxy_set_header Host $host;
  proxy_set_header X-Real-IP $remote_addr;
  proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
  proxy_set_header X-Forwarded-Proto https;
''
&&
  (files.extraConfig or "") == ''
    proxy_hide_header Strict-Transport-Security;
    add_header Strict-Transport-Security "max-age=15552000" always;
  ''
&& builtins.all (name: name == "files.example.invalid" || (hosts.${name}.extraConfig or "") == "") (
  builtins.attrNames hosts
)
&& davRedirect "caldav"
&& davRedirect "carddav"
&& proxy "files" "127.0.0.1:18082" false ''
  proxy_http_version 1.1;
  proxy_set_header Connection "";

  proxy_set_header Host $host;
  proxy_set_header X-Forwarded-Host $host;
  proxy_set_header X-Forwarded-Proto https;
  proxy_set_header X-Forwarded-Port 443;

  proxy_set_header X-Real-IP $remote_addr;
  proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
''
&& proxy "agent" "192.0.2.23:8080" true ''
  proxy_set_header Host $host;
  proxy_set_header X-Real-IP $remote_addr;
  proxy_set_header X-Forwarded-For $remote_addr;
  proxy_set_header X-Forwarded-Host $host;
  proxy_set_header X-Forwarded-Proto https;
  proxy_set_header X-Forwarded-Port 443;

  proxy_read_timeout 3600s;
  proxy_send_timeout 3600s;
  proxy_buffering off;

  allow 127.0.0.1;
  allow ::1;
  allow 192.168.0.0/24;
  deny all;
''
&& hosts."homebox.example.invalid".locations."= /api/v1/users/register".return == "403"
&& proxy "homebox" "unix:/run/homebox-access/socket/api.sock" false ''
  allow 127.0.0.1;
  allow ::1;
  allow 192.168.0.0/24;
  deny all;

  client_max_body_size 10m;
  proxy_cookie_flags ~ secure;
  proxy_set_header Host $host;
  proxy_set_header X-Real-IP $remote_addr;
  proxy_set_header X-Forwarded-For $remote_addr;
  proxy_set_header X-Forwarded-Host $host;
  proxy_set_header X-Forwarded-Proto https;
  proxy_set_header X-Forwarded-Port 443;
''
&& virtualisation.podman.defaultNetwork.settings.dns_enabled
&& virtualisation.oci-containers.backend == "podman"
&& actualBudget.ports == [ "127.0.0.1:18081:5006" ]
&& nextcloud.ports == [ "127.0.0.1:18082:80" ]
&&
  nextcloud.volumes == [
    "/var/lib/nextcloud/html:/var/www/html"
    "${defaults}:/var/www/html/config/stonebark.config.php:ro"
  ]
&& nextcloud-db.volumes == [ "/var/lib/nextcloud/postgres:/var/lib/postgresql/data" ]
&& (nextcloud-redis.volumes or [ ]) == [ ]
&& (nextcloud-db.ports or [ ]) == [ ]
&& (nextcloud-redis.ports or [ ]) == [ ]
&& environment.POSTGRES_HOST == "nextcloud-db"
&& environment.REDIS_HOST == "nextcloud-redis"
&& builtins.elem environment.POSTGRES_HOST dependsOn
&& builtins.elem environment.REDIS_HOST dependsOn
&& environment.POSTGRES_DB != ""
&& environment.POSTGRES_DB == nextcloud-db.environment.POSTGRES_DB
