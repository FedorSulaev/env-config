# Stonebark: Nextcloud restore rehearsal

For actual recovery use the [Stonebark operator command](../../hosts/stonebark/restic.md#restore-nextcloud-on-stonebark).
This directory is a developer test only. Never run `guest.py` directly. Do not
provide backups, personal files or credentials to the test or an agent.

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
The restore phase calls the production `plan` and `extract` functions inside a
network namespace with synthetic, read-only media. It covers a dry run, full
Restic data check, verified extraction, matching file digest and catalog entry,
anonymous access denial, and a disposable account upload/download. Fresh local
PostgreSQL and Redis and the PHP test server substitute for Podman. No VM,
real secrets, systemd transitions or host filesystem replacement are exercised.
`tools/test_stonebark_restore.py` tests the cutover using temporary directories
with service management, import and web probes replaced by test doubles.
This does **not** verify the nightly capture, production logins or recovery media.
