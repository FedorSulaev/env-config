# Stonebark service backups — operator runbook

**Stonebark opts into nightly downtime at 06:17 Europe/Bucharest.** The module defaults remain off; the Stonebark output enables both options. The first capture is scheduled, not a manual trial. No automatic initialization, pruning or catch-up after a missed night. Do not run `restic.py` directly. A local recovery copy does not protect against loss of the machine, fire or a privileged attacker. Plan a separate offline or off-site copy.

## Rehearse without a host configuration

On a non-root x86_64 Linux development host with sandboxed Nix, local KVM and the reviewed public nixpkgs source already present, run from the worktree root:

```sh
pin=$(jq -er '.nodes[.nodes.root.inputs.nixpkgs].locked.narHash' flake.lock) &&
src=$(nix-store --print-fixed-path --recursive sha256 "$pin" source) &&
test -d "$src" && nix build --file tests/restic.nix --arg nixpkgs "$src" \
  --no-link --print-out-paths --option builders '' --max-jobs 2 --cores 2
```

Only the disposable VM formats virtual disks and creates a test repository. It exercises systemd, Btrfs, encrypted Restic, PostgreSQL and SQLite. Test-only substitutes stand in for SOPS, SATA SMART, application units and the Podman transport. Faults include an interrupted export and a simulated nonzero exit after a real snapshot. This does **not** test the host, actual containers or application logins. Also run the [synthetic gates](../../tools/README.md).

The [Nextcloud integration test](../../tests/recovery/README.md) exercises the recovery code with a disposable application and no private inputs. It does not replace the operator procedure below.

## Before any live work

Each step requires owner approval. Do not use installation recipes, modify filesystems or point a recovery test at live application paths.

1. Verify the existing `/srv/storage` mount, filesystem UUID, dedicated single-device Btrfs HDD, SMART self-test/health, device error counters and separate source disk. Confirm it is not shared and there are no competing mounts. Check Btrfs metadata and data space as well as `df`: budget for initial data, daily changes, full SQL exports, staged reflinks and future maintenance. The 10% free-space guard is a floor, not a capacity estimate. Keep root-owned `/srv/storage` non-writable by group/others. Use root-only `0700` directories `backups` and `backups/stonebark` on that filesystem, no symlinks or nested mounts. Reserve `/var/lib/stonebark-backup` exclusively for this job on the source Btrfs filesystem.
2. Separately authorize **one-time** repository initialization at `/srv/storage/backups/stonebark` only after independently checking the disk, mount and empty destination. Never initialize over a missing or inaccessible existing repository. Use a protected password file, not arguments, chat, logs or Nix text. Add and test a second independent Restic key held off this machine. Retain the expected full repository ID, filesystem UUID, configuration and image versions, SOPS recovery material, Homebox pepper and any separate budget unlock method independently. Do not rely on a key stored only inside the backup.
3. Provide root-only SOPS entries in the host's encrypted input: `restic_password` (dedicated one-line password) and `restic_identity` (two lines: filesystem UUID, then full Restic repository ID from authenticated `restic cat config`). Review the private input selection separately. Never put actual values in this tree. Confirm the runtime files under `/run/secrets` are readable only by root.
4. Confirm service units, ownership, application paths, compatible PostgreSQL tools and sufficient dump privileges. Verify that the HTML volume contains all required Nextcloud data/config/apps/themes. External storage, linked targets, arbitrary home directories and other VMs are not included. Hermes includes its entire service directory, including potentially sensitive state, projects and caches; review size and scope. No live PostgreSQL data directory or disposable Redis cache is copied.
5. Agree an exclusive maintenance window. Sync clients; finish Office edits, background jobs and Hermes tasks. Drain all other writers including any cron jobs, separate gateways or interactive sessions. Do not change mounts, keys or unit state during a backup. **Do not schedule** if exclusivity and clean stops cannot be assured. The job deliberately stops the Nextcloud web container instead of toggling application maintenance flags. This is a write barrier only if all other writers are drained. Preserve existing maintenance flags. Hermes will be unavailable during its capture: operate from an independent console.

## First scheduled capture

Do not activate unrelated changes to obtain the first backup. In particular, if [Nextcloud hardening](nextcloud.md) is not deployed, keep it out of the first generation. Prepare a separately reviewed backup-only generation from the running baseline with the matching input pin, lock guard, Stonebark opt-in and Restic module. Verify the entire generation delta before owner approval. Do not switch to a combined generation until its other rollout gates pass.

After authorized activation, verify `restic-backups-stonebark.timer` is active and `systemctl list-timers --all restic-backups-stonebark.timer` shows the next local 06:17. If inactive, investigate before relying on it; a switch is not proof the timer started. The host must be on. Reserve the window every night, including a quiet Hermes queue: this job stops the gateway and does not drain agent work for you. If other writers cannot be excluded, keep scheduling disabled (`nightly = false`).

Observe the first scheduled run from an independent console. Review `restic-backups-stonebark.service` result and restricted journal, then verify every service's health and application access; systemd `active` alone is not readiness. On failure suspend further scheduling with approval and investigate before the next timer event.

For `podman-actualBudget.service` only, systemd treats numeric exit 143 as success and forces a restart for that exit outside a requested stop. This preserves recovery even though an unexpected 143 no longer counts as a failure. Check restart counts as well as failures. The exit code does not prove that writes finished: keep the quiet window and verify that the unit reached `inactive` before capture and resumed afterwards. Do not accept `failed` as a stopped writer.

For `hermes-agent.service`, systemd runs the packaged `gateway.systemd_stop_mark` helper before sending SIGTERM. It marks the current gateway PID, not its workers. This does not drain jobs. The marker is best-effort: verify the gateway reached `inactive` within the backup's 60-second stop budget and came back after capture. If shutdown fails, investigate the unit and helper rather than accepting exit 1. Recheck the helper when upgrading Hermes.

The job checks the destination, authenticated repository and sources first. It pauses one active writer at a time, stages a private archive-preserving reflink copy and resumes it before the HDD transfer. Nextcloud's PostgreSQL globals and custom database dump are exported during the same pause as its files. The four captures are **not** a simultaneous machine snapshot. Preparation has a 15-minute timeout plus termination/cleanup time; measure real downtime. Staging and dumps are sensitive plaintext on the source disk. Restrict access and account for filesystem snapshots retaining them.

A successful transfer must produce one snapshot tagged with the systemd invocation ID. The first run and the next run at least 30 days after a full read use `restic check --read-data`; otherwise a metadata check is due after seven days. Only after successful verification and staging cleanup is `backups/stonebark.receipt` replaced on the HDD (full snapshot ID and start time in Unix seconds). This root-only hint is not authenticated evidence on its own. Keep independent records of known-good restore points. Never assume `latest` is complete: exit 3 can leave a partial snapshot.

Do not count the first snapshot as recoverable until an isolated application restore passes. Expect roughly a day of possible loss, longer on missed or failed runs. Check `stonebark-backup-status` as operator daily for free space, receipt age and integrity-check ages; a pending job, missing records, clock reversal or receipt at least 30 hours old requires investigation. It is a local receipt check, not a new repository scan. Also inspect the timer, unit result and local Gatus application checks. No new listeners or notifications.

## Restore Nextcloud on Stonebark

`stonebark-restore` is installed with the backup module. It never runs automatically.
No restore or test is required to install it. Use the activated generation, not a
standalone script: recovery depends on its systemd startup guards. Only the
owner operates this tool as root on a trusted local console. Never give an agent
access to the backup, passwords, database, extracted files or console output.

### Identify and inspect

Use the matching Stonebark generation, mounts, SOPS identity and Restic password.
Keep independent records of the full IDs and matching root-only receipts; the
current receipt is replaced nightly. The disk at `/srv/storage` must match the
recorded Btrfs UUID and repository ID. Protect the original media; prefer an
immutable offline copy. For a different disk/UUID, lost SOPS access or version
mismatch use the manual isolated procedure below, not a bypass. No concurrent
operators, mounts, jobs, pruning or writers. Work outside the backup window:
the command holds the same nonblocking directory lock as Cron, which skips
busy ticks. Restic runs without repository locks or cache, including on read-only
media. A full read or import may time out after an hour; investigate before retrying.

```sh
stonebark-restore list
stonebark-restore verify
# Set id from an independently recorded successful run, never just the newest entry.
stonebark-restore nextcloud --snapshot "$id" --dry-run
# Optional extraction only; use a different new export-NAME for each attempt.
stonebark-restore nextcloud --snapshot "$id" --target /var/lib/stonebark-backup/export-inspect
```

`list` includes candidates, not a guarantee of success. `verify` reads all data.
For an older snapshot, add `--receipt /absolute/path/to/archived.receipt` to
`nextcloud` (original root-owned 0600/0400 file, not reconstructed from a listing).
Dry-run checks selection, receipt, space and the Restic plan, not application
readiness. Both write modes check all data first, restore with `--verify`,
and never overwrite an export. The export parent must be an existing private
root-owned directory. Find `nextcloud/` and `nextcloud.dump` under the new
export's `var/lib/stonebark-backup/capture/`. Treat them as sensitive, executable
input. Review provenance, archive contents, links, roles, data coverage and
compatibility offline before applying. Do not import `globals.sql` automatically.

### Replace only the Nextcloud pair

**Downtime and data loss after the selected snapshot.** Use only with trusted,
reviewed Stonebark Nextcloud 35.0.4 data, local HTML/data, standard `oc_` tables,
the matching pinned images already available locally, and matching application
and database credentials. A generation switch can restart units: never combine it
with recovery or a version upgrade. The original HTML and PostgreSQL volume
directories must exist (empty ordinary directories on a fresh install are OK).
Budget working space for the entire snapshot and at least five times the dump size
for import plus 10% reserve. This is a conservative check, not an upper bound.

Physically isolate the host from clients and outbound traffic first. Pause sync,
drain all writers and assure no pending jobs. Stop Nginx independently with
approval (other sites also become unavailable); it must remain stopped. Resolve
failed or interrupted jobs first. Keep external isolation even through a reboot.
Only then, from the private console:

```sh
stonebark-restore nextcloud --snapshot "$id" --apply
```

Confirm with `RESTORE ` followed by the independent full ID. Record the printed
private work directory under `/var/lib/nextcloud/`. Extraction and validation
precede cutover. The command stops active backup and Cron timers, stops web,
Redis and PostgreSQL, moves both old directories aside and initializes a fresh
database via the configured service. It imports the custom dump in a transaction
as the configured database user, without old owners or privileges. It starts
fresh Redis and the restored web application, checks the file catalog, Redis,
service states and `occ status`, refreshes the data fingerprint, and resumes only
previously active timers. It does not restart Nginx. Privately check the units,
login, representative file contents, access denial and shares before admitting
traffic; bring Nginx back under isolation for HTTPS checks. Verify Cron and the
next backup. Clear stale clients carefully before resync. Keep the work directory
(including the plaintext dump and `previous/` pair) protected until recovery is
accepted; cleanup needs separate authorization.

### Interrupted restore or rollback

Stop on **any** error, including a failed sync. Do not retry, reboot, switch
generations, delete staging or clear markers blindly. A timed-out systemctl or
Podman client can leave work running. Inspect jobs, containers and private logs.

1. Isolate clients. Stop Nginx and both timers, drain backup, Cron and Office,
   then stop web, Redis and DB. Verify inactivity and no remaining writers.
   `/var/lib/nextcloud/.restore-pending` blocks new backup, Cron, Office and web
   starts, except that `/run/stonebark-restore-testing` permits the web probe.
   Only after the restore process and all jobs have exited, remove any stale
   probe exception. Verify it is absent **before any rollback moves**.
2. Identify both originals and the matching private work directory (`WORK`).
   Before cutover the original pair is untouched. During cutover the pending
   directory holds `source` (work directory name), `timers` and any originals
   already moved. Some may still be live. After cutover these records and both
   originals are in `WORK/previous/`. Check both locations even on failure:
   the last sync can fail after the rename. Stop if anything is uncertain.
3. **Keep an existing pending directory in place**, including on resuming an
   interrupted rollback. If absent after cutover, first create a new root-only
   interlock with `mkdir -m 0700 /var/lib/nextcloud/.restore-pending` (no `-p`).
   Retain `WORK/previous/` and record the rollback paths privately. In either
   case run `sync -f /var/lib/nextcloud` and require exit status zero **before
   moving anything**. Check every subsequent sync the same way.
4. On that same filesystem, for each of `html` and `postgres` moved aside,
   preserve any replacement at a new private path and rename its original back
   to `/var/lib/nextcloud/` under its exact name. Leave unmoved or already
   returned originals in place. Never mix generations, merge or overwrite.
   Keep the interlock through all moves and any interruption.
5. Confirm the complete matching original pair at the live paths and run
   `sync -f /var/lib/nextcloud` successfully. **Only then** rename the pending
   directory into new private retained storage on the same filesystem. Check
   `sync -f /var/lib/nextcloud` again before starting DB, Redis and web. Verify
   application and fingerprint before reconnecting, and restore the recorded
   timers and ingress. Rolling back NixOS alone does not roll back application state.

## Recover into an empty, disconnected environment

Rehearse before scheduling and at least quarterly; record the date, verified snapshot ID, elapsed time, coverage and failures privately. Never restore over running state.

1. Prepare a trusted isolated recovery host with outbound activity disabled and a private empty destination. Preserve the original media. Use the independent unlock file and an isolated repository copy. Set `RESTIC_REPOSITORY` and `RESTIC_PASSWORD_FILE` to those recovery paths. Match the repository ID against the independent record. Run `restic check --read-data`. Resolve any failure before proceeding.
2. Cross-check the receipt against `restic snapshots --json` and independent records. Inspect `restic ls "$id"` for the expected full ID and complete set. Run `restic restore "$id" --target "$empty" --verify`. Under `$empty/var/lib/stonebark-backup/capture`, check file hashes, owners, permissions and required links. Restore all parts of an application from the same ID; treat restored code and SQL as untrusted until reviewed.
3. **Nextcloud:** inspect `globals.sql` for roles, privileged statements and credentials. Recreate required roles on a fresh compatible cluster. Create an empty database with the correct owner and use `pg_restore --exit-on-error -d nextcloud nextcloud.dump` against that isolated cluster. Pair `nextcloud/` with `/var/lib/nextcloud/html`, matching secrets and application version. Start with fresh Redis, maintenance isolation and jobs disabled. Verify login, files, shares and denied access; follow Nextcloud's data-fingerprint guidance before clients resync.
4. **Actual:** map `actualbudget/` to `/var/lib/actualbudget`. Verify balances and a test sync using isolated clients. Unsynced client work is not covered. **Homebox:** map `homebox/` to `/var/lib/homebox`, including SQLite sidecars and attachments. Use the matching pepper, ownership and image. Verify integrity, login, search and an attachment hash.
5. **Hermes:** map `hermes/` to `/var/lib/hermes` offline. Keep gateway, dispatch, timers, webhooks and external access disabled. Verify database integrity, profile separation, boards, attachments, skills and working files. Reconcile pending work and schedules before any separately approved restart so nothing replays. Recreate Nix-managed links from the matching configuration.

## Failures, retention and rollback

Each `systemctl` call has a 60-second timeout. Terminating the client does not necessarily cancel activation. After a timeout, inspect `systemctl list-jobs` and the affected unit's state before attempting recovery or retrying the backup.

The job attempts to resume a paused unit even on interruption. Check all writers independently after any failure, especially after power loss. Preserve previous receipts. A pre-existing `capture` blocks a new run: verify no job owns it and review any orphaned plaintext, pending marker and locks before separately authorized cleanup. Do not blindly unlock, delete, reinitialize or rerun. A successful retry clears the pending marker.

No automatic forget or prune. Only after a verified restore, measure growth and review `restic forget --dry-run --group-by host,paths --keep-daily 7 --keep-weekly 4 --keep-monthly 3`. Exclude incomplete points from retention decisions and preserve the last proven recovery set. Any deletion needs separate authorization. To roll back, disable scheduling, allow active work to finish, verify services and disable the module in an approved generation. Keep the repository, receipts and recovery credentials. A generation rollback does not restore application data.
