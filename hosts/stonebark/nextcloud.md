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
- Record the previous values and their sources. Rule out competing definitions,
  including environment overrides in **both** web and CLI. [Nextcloud](https://github.com/nextcloud/server/blob/v35.0.4/lib/private/Config.php)
  reads `config.php`, then naturally sorted `*.config.php` (later wins), then
  prefers `NC_` overrides. The read-only store fragment contains the HTTPS
  hostname and two regional/scheduling defaults, never credentials. Verify the
  container can reach that hostname over trusted HTTPS through Nginx.
  No updater is added; Nextcloud itself can later persist merged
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
ownership changes. Run `nc-occ config:system:get KEY --output=json` separately
for `overwrite.cli.url` (the same HTTPS origin as the Nextcloud virtual host,
not container-local HTTP), `maintenance_window_start`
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

## Host CLI

Use `nc-occ status` on Stonebark. It uses existing sudo permissions for rootful
Podman and runs `occ` as `www-data` in the running Nextcloud container. It
does not start the container, attach a terminal or coordinate with backups.
Schedule mutating commands separately from Cron, Office setup and Restic.

Check `nc-occ config:system:get overwrite.cli.url` and refresh Administration
Overview. Nextcloud tries this URL first for its heartbeat check. If HSTS is
still flagged, compare the container's HTTPS response with the browser's.
To roll back just this CLI change, revert it and recreate the web container
with the previous fragment. Verify the prior effective URL and check for a
persisted override in `config.php`; leave Nginx and HSTS intact.

## Two-factor authentication

Stonebark requires a second factor for all current and future users. The
read-only fragment sets policy, not enrollment. Keep a working provider enabled
and store recovery codes separately from the authenticator and Nextcloud.
Before switching, confirm a fresh administrator login with a second factor,
retain console access and record the prior policy privately. Check for later
fragments or `NC_` overrides. Clients without interactive login need app passwords.

[Nextcloud 35.0.4](https://github.com/nextcloud/server/blob/v35.0.4/lib/private/Authentication/TwoFactorAuth/MandatoryTwoFactor.php)
checks the string `'true'`, not a PHP boolean. Empty arrays do not clear older
group entries during recursive configuration merging. `null` makes the reader
use the empty defaults for both lists. Recheck this behavior on upgrades.

After the approved rebuild, run `nc-occ twofactorauth:enforce` **without flags**.
Expect `Two-factor authentication is enforced for all users` with no exceptions.
Verify a fresh login in a private window before closing the original session,
then check Administration Overview. The warning alone cannot confirm the scope.

To roll back, revert the policy in Nix and recreate the container. Check the
effective policy again: Nextcloud may have persisted merged values in `config.php`.
Reconcile any remaining differences with the recorded settings under separate
approval. Removing enforcement does not remove personal factors or restore access
to a locked account. Use a saved recovery code if the authenticator is lost.

## Outgoing system email

Use a dedicated SMTP2GO user, with open and click tracking disabled (including
for reset links). Verify the sending domain first. If it has no inbound mail,
direct bounce notifications to a monitored address instead of the sender.

In the encrypted Stonebark SOPS file, `nextcloud_smtp_env` is one multiline
string containing exactly three unquoted `NAME=value` lines: `SMTP_NAME`,
`SMTP_PASSWORD` and `MAIL_DOMAIN` (the verified domain, without `nextcloud@`).
Do not use the shared `nextcloud_env`: PostgreSQL receives that file too.
Check privately for duplicate keys and overrides. Confirm the persisted
`config/smtp.config.php` matches the [image's SMTP fragment](https://github.com/nextcloud/docker/blob/d4b0e03ac41ab20b301cbe0377d34333def83434/35/apache/config/smtp.config.php);
an existing installation may retain an older copy. Treat container metadata,
configuration and backups as sensitive. Never print the credentials.

Activation or credential rotation can restart the web container. Use the
rollout gates above. Run `nc-occ config:system:get KEY` separately for
`mail_smtphost`, `mail_smtpport` and `mail_smtpsecure`. Expect `mail.smtp2go.com`,
`465` and `ssl` (implicit TLS), respectively. With approval, use
**Administration → Basic settings → Send email**
and verify receipt and sender. For rollback, revert the coupled pin and SMTP
configuration together, recreate the web container and check for persisted
mail settings. Revoke unused credentials at the provider.

## Nextcloud Office

`nextcloud-office.service` enables [Nextcloud Office and built-in Collabora CODE](https://docs.nextcloud.com/server/stable/admin_manual/office/installation.html)
on boot or when the unit is deployed. It uses Nextcloud's `occ` as `www-data`,
the existing HTTPS hostname and the same lock as Cron and Restic. No second
hostname, public port or external document service is needed. Nix declares
the apps and endpoint; Nextcloud selects compatible App Store releases for
missing apps. Installed versions persist and follow normal app updates.

Before switching, record existing app states and Office settings. Resolve any
competing editor (including ONLYOFFICE) first. The container needs App Store
access for installation and must reach its own trusted HTTPS URL. Allow space
for CODE extraction in the container's temporary directory. After switching,
check `systemctl status nextcloud-office.service` and edit, save and reopen a
document in Files.

The Nextcloud CLI can be ready before CODE responds over HTTPS. On exit 1
from `richdocuments:activate-config`, the unit waits 10 seconds and checks
for a different Office server before retrying just activation. It makes at
most 10 attempts under the same lock (up to 90 seconds of waits plus command
time, within the unit's 12-minute timeout). Other exit codes stop immediately.
`journalctl -u nextcloud-office.service` reports attempts and the failure
stage when recognized, not raw activation output. For persistent failures,
check container HTTPS access, the Office admin page and CODE startup before
retrying `nextcloud-office.service`. No full rebuild is needed for a retry.

To roll back Office alone, revert its module and import first. Restore prior
Office settings and disable only newly enabled apps with `occ app:disable`.
The system generation does not revert Nextcloud's database or remove apps.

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
