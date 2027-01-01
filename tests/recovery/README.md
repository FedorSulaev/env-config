# Stonebark: Nextcloud restore rehearsal

Manual, standalone test. Nothing is imported by a host, scheduled or activated.
Never run `guest.py` directly. Do **not** give an agent access to the backup.

## Developer self-test (no private inputs)

Use a non-root x86_64 Linux account with sandboxed Nix, the reviewed public
nixpkgs source present, and unprivileged user namespaces available. From the
worktree root, with a writable absolute `TMPDIR`:

```sh
pin=$(jq -er '.nodes[.nodes.root.inputs.nixpkgs].locked.narHash' flake.lock) &&
src=$(nix-store --print-fixed-path --recursive sha256 "$pin" source) &&
test -d "$src" &&
out=$(nix-build ./tests/recovery --arg nixpkgs "$src" --no-out-link \
  --option builders '' --max-jobs 2 --cores 2) &&
./tools/run python3 -IB tests/recovery/test.py "$out/bin/rehearse-nextcloud"
```

The test uses `--self-test` to install Nextcloud 35.0.4 with PostgreSQL 17,
create a file, dump the database and back up the fixture with encrypted Restic.
It rejects a receipt pointing to a different, newer snapshot, then restores the
selected snapshot. Only the synthetic run uses a pre-backup user password to
read back the original file over WebDAV. It also checks scratch cleanup.
This does **not** verify the nightly capture, production logins or recovery media.

## Owner only: detached copy (separate approval)

The runner executes restored PHP and SQL. Treat both as untrusted. Bubblewrap is
not a substitute for an empty disposable VM. Review the selected snapshot,
code, database contents and required links privately before use. Follow the
[full recovery checklist](../../hosts/stonebark/restic.md#recover-into-an-empty-disconnected-environment)
for the remaining checks. Do not mount the original HDD, production volumes,
secrets directory, host sockets or a live repository, even read-only.

1. Preload the reviewed runner and its complete Nix closure into a trusted
   x86_64 Linux VM before introducing any data. Remove network adapters, port
   forwarding, shared folders, clipboard and guest integrations. Use a private
   console, no snapshots, no swap and encrypted disposable storage. Keep the
   environment offline through destruction. No concurrent users or writers.
   First run the synthetic test there (`rehearse-nextcloud --self-test`). Stop
   if namespaces are unavailable; do not run as root or weaken isolation.
2. Provide an immutable, independently copied repository and matching receipt
   at `/mnt/recovery/stonebark` and `/mnt/recovery/stonebark.receipt` on a
   read-only filesystem, readable by the recovery user, no nested mounts or
   symlinks. `--no-lock` is only safe on this static copy. Allow private disk
   for a plaintext Nextcloud restore plus dump, and RAM/tmpfs space for another
   HTML tree, expanded database, indexes, cache and processes. Each phase has
   a one-hour timeout including the full repository read in the restore phase.
3. Set `TMPDIR` to an empty absolute private directory on the disposable disk.
   Both it and `/run/stonebark-rehearsal` must belong to the unprivileged caller,
   mode `0700`. In the latter, provide two regular files owned by that user,
   mode `0400` or `0600`, no symlinks. Use a private provisioning method, not
   command arguments, shell history, chat or the Nix store:
   - `unlock`: the independently held Restic recovery password, one line.
   - `expected`: five lines in order: full repository ID; full known-good
     snapshot ID; internal Nextcloud user ID; top-level filename; lowercase
     SHA-256 of that file. Use independent trusted records, not values inferred
     from the copy or receipt. Both IDs are 64 lowercase hex characters. Use a
     nonempty local, unencrypted reference file present at capture time; the
     user ID and filename must match `[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}`.
     If no independent sample exists, prepare one for a future capture instead.
4. From the preloaded package run `rehearse-nextcloud --copy` once. Require
   exit 0 and the final cleanup marker. A partial PASS is not success. Record
   the snapshot ID, date, elapsed time, coverage and result privately. On ANY
   outcome, including a crash, power off and destroy the VM, transient keys,
   scratch and disposable copies. Never reconnect or promote the clone. The
   runner cleans its temporary tree on normal exit, not operator inputs or
   interrupted VM storage. Keep the original media and independent keys safe.

## What a pass means

The restore namespace matches the independent IDs, receipt, capture path and
invocation tag format, runs `restic check --read-data`, then `restore --verify`
for `nextcloud/` and `nextcloud.dump` only, never `latest`. The application
namespace gets read-only restored inputs and `expected`, not the repository or
unlock file. It checks the reference digest and corresponding `oc_filecache`
path and size, uses a fresh database and Redis, and requires a ready 35.0.4
installation with local `/var/www/html/data`. The clone runs on private
loopback with no scheduler. Anonymous WebDAV must return 401; a disposable
clone-only account must authenticate, upload and retrieve exact test bytes.

No existing password is required for copy mode. This is a functional sample,
not proof of existing account access, shares, 2FA, Office, proxy behavior or a
complete machine restore. The test substitutes PHP's local server for the
container, imports without original ownership or grants, does not execute
`globals.sql`, and does not verify original filesystem ownership or other apps.
