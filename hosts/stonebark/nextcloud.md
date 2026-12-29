# Stonebark Nextcloud rollout gates

**DO NOT DEPLOY without a verified backup, a successful isolated restore and
separate owner approval.** Merging is not activation. Keep the current mode
and generation until ready. Check the entire generation delta: don't bundle
an image upgrade, migration or unplanned [Cron transition](../../tools/README.md#evaluate-devdsk-stonebark-the-iso-or-breezora-offline-x86_64-linux).

## Before switching

- Retain the previous generation and image independently. Verify a consistent
  PostgreSQL dump plus matching HTML (including config, data, apps and themes),
  credentials and any external data. Rehearse recovery with jobs isolated.
- Confirm a healthy, initialized 35.0.4 Apache installation, no maintenance or
  pending upgrade. Check the real paths, ownership and permissions privately:
  nonempty `version.php` and `config/config.php` under `/var/lib/nextcloud/html`,
  config writable by `www-data`, no symlinks or conflicting mounts. Reserve
  `config/stonebark.config.php`: absent on first use, at most a verified empty
  regular mount stub on restart. Stop on any collision or unexpected state.
- The [entrypoint](https://github.com/nextcloud/docker/blob/d4b0e03ac41ab20b301cbe0377d34333def83434/35/apache/entrypoint.sh)
  excludes config from upgrade sync and seeds it only when absent or empty.
  A nested bind would suppress seeding. The unit checks installation markers
  and rejects a nonempty target or symlinked mount paths. These checks don't
  validate the installation. Never bootstrap with this mount. Restore the
  complete volume first; recheck entrypoint behavior before changing images.
- Record both previous values and their sources. Rule out competing definitions,
  including environment overrides in **both** web and CLI. [Nextcloud](https://github.com/nextcloud/server/blob/v35.0.4/lib/private/Config.php)
  reads `config.php`, then naturally sorted `*.config.php` (later wins), then
  prefers `NC_` overrides. The store fragment is public, read-only and sets just
  two values. No updater is added; Nextcloud itself can later persist merged
  values to `config.php` on other writes.
- Validate trusted HTTPS on every client path, certificate renewal and recovery,
  and no HTTP-only use of this hostname on other ports. First complete a
  separately approved short HSTS trial (e.g. `max-age=300`). This configuration
  goes straight to `15552000` seconds on the Nextcloud host only, without
  preload or `includeSubDomains`. Each valid response renews the cached policy;
  certificate failure can lock out clients.

## Authorized rollout and verification

Allow downtime for web container recreation and Nginx reload/restart. Quiesce
writes, drain jobs and exclude concurrent backups. Follow the Cron procedure
above; rule out competing schedulers. Verify the same writable HTML volume,
only the additional file mounted read-only and readable as `www-data`, and no
ownership changes. As that user in `/var/www/html`, run `php -d apc.enable_cli=1
occ config:system:get KEY --output=json` separately for `maintenance_window_start`
(integer `22`) and `default_phone_region` (string `"RO"`, for numbers without a
country prefix). Check admin warnings, login, sync and two successful Cron ticks.

The five-minute cadence stays unchanged. Non-time-sensitive jobs are eligible
from 22:00 UTC, nominally for four hours; [35.0.4](https://github.com/nextcloud/server/blob/v35.0.4/core/Service/CronService.php#L141-L161)
also includes the 02:xx hour. This isn't maintenance mode or a hard stop.
[Restic](restic.md) is scheduled at 06:17 Bucharest time (03:17 or 04:17 UTC),
after these hours. Long jobs can still overlap. Backup preparation waits for
the Cron lock within its 15-minute limit; check both units after the first run.

Verify exactly one `Strict-Transport-Security: max-age=15552000` over trusted
HTTPS on normal responses, errors and both `/.well-known/{caldav,carddav}`
301s to the same HTTPS host's `/remote.php/dav/`. Compare other headers,
HTTP redirects (no HSTS) and unrelated hosts with baseline.

## Rollback with approval

Serve `max-age=0` over **valid HTTPS** on the same host, still hiding upstream
HSTS. Removing the header alone won't clear clients' caches. Maintain valid TLS
until clients revisit or the last long policy expires. With writes drained,
revert the configuration and recreate the container without the fragment;
check for a leftover stub (even an empty unreadable file can break startup)
and persisted values before resuming. Reconcile any drift separately with the
owner. Verify prior values, job mode and service health. A generation rollback
cannot restore data: on damage stop writers, preserve failed state and recover
the matched database, files, secrets and image from the verified recovery point.
