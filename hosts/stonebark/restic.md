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

Use the separate [Nextcloud application rehearsal](../../tests/recovery/README.md) to test a database and file restore through WebDAV. Its synthetic self-test needs no backup access. Only the owner may run the copy procedure in a disposable, disconnected VM; it does not replace the complete recovery checklist below.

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
