# Stonebark Homebox (owner only)

[Homebox v0.27.1](https://github.com/sysadminsmedia/homebox/releases/tag/v0.27.1),
Docker Hub `0.27.1-rootless`, pinned by Linux amd64 manifest in [homebox.nix](homebox.nix).
Track security releases separately from the four-image matrix. The system Podman
unit runs the app as 65532, with no network, published ports or Nginx route.
SQLite, local search and uploads use `/data`. Don't enable invitations, demos,
external lookups, remote attachments or integrations. Don't submit barcodes to
third parties, including from the browser.

## Owner prerequisites and first account

1. Before building for activation, check UID/GID 65532 and the `homebox` names
   are free, no other workload uses that identity, and the paths are new or
   trusted. Back up first. Protect root, system Podman and service UID access
   like the data; never dump the application process environment.
2. In the separate private SOPS workflow, set Stonebark `homebox_pepper` to
   32 random bytes encoded as 64 lowercase hex digits, no prefix. This supplies
   `HBOX_AUTH_API_KEY_PEPPER` only inside the container. Generate once securely;
   never print it, put plaintext in Git, Nix or command arguments, or rotate
   on restart. Preserve it for recovery. The **selected** private input must
   include the encrypted key; the unchanged lock doesn't pick up new commits.
   Review any pin and fixture-lock guard updates separately before activation.
3. After owner activation, refresh the owner login. Verify only the owner has
   supplementary group `homebox`, `/run/homebox-access` is root:homebox 0710, and a
   non-member cannot connect. As owner check readiness (not just unit state):

   ```sh
   sock=/run/homebox-access/socket/api.sock
   curl -q -fsS --noproxy '*' --unix-socket "$sock" http://localhost/api/v1/status
   ```

   Expect socket 0660, health true, demo and allowRegistration false. Verify no
   host TCP listener/publication on IPv4 or IPv6. Stop on any mismatch.
4. On an empty instance only, **without any forward**, stop `podman-homebox.service`
   and verify it stopped. In the same system Podman context run this temporary
   foreground instance using the exact pinned image as `image` (not a tag).
   Use the same validated, unchanged secret file as the unit:

   ```sh
   podman run --rm --timeout=600 --pull=never --network=none --user=65532:65532 --cap-drop=ALL \
     --security-opt=no-new-privileges --read-only --ulimit=core=0:0 --no-healthcheck \
     -v /var/lib/homebox:/data -v /run/homebox-access/socket:/socket \
     -v /run/secrets/homebox_pepper:/pepper:ro --env HBOX_OPTIONS_ALLOW_REGISTRATION=true \
     --env HBOX_OPTIONS_GITHUB_RELEASE_CHECK=false --env HBOX_DEMO=false \
     --env 'HBOX_WEB_HOST=unix?path=/socket/api.sock&mode=660&remove_existing=true' \
     --entrypoint=/bin/sh "$image" -ec '
       p=$(cat /pepper)
       test "${#p}" -eq 64
       case "$p" in *[!0-9a-f]*) exit 1 ;; esac
       export HBOX_AUTH_API_KEY_PEPPER="$p"
       exec /app/api'
   ```

   From a second trusted owner shell, pipe one JSON object (`name`, `email`,
   `password`) from a secure source into the following command; no shell history,
   tracing or temporary plaintext. Expect HTTP 204.

   ```sh
   curl -q -fsS --noproxy '*' --unix-socket /run/homebox-access/socket/api.sock \
     -H 'Content-Type: application/json' \
     --data-binary @- -o /dev/null -w '%{http_code}\n' http://localhost/api/v1/users/register
   ```

   Stop immediately, even on failure (ten-minute backstop). Confirm exit before
   starting the normal unit. Repeat step 3; verify ordinary registration returns
   403 and only your account exists. Never issue group invites (token exception).

## Private use

Leave closed unless you verify an existing owner-key-only SSH path, host key,
stream-local forwarding and a trusted single-user client. From that client only:

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:17745:/run/homebox-access/socket/api.sock OWNER@STONEBARK
```

Use `http://127.0.0.1:17745` in an isolated browser profile, check login and a
sample item, then close the tunnel. Never forward on a shared device or bind
wildcards. Phone access is unverified: require equivalent private forwarding and
client isolation first. Don't open ports or change SSH policy as a workaround.

## Recovery and rollback

Close forwards, stop the unit, confirm no writer, and take a consistent encrypted
off-host copy of **all** `/var/lib/homebox` (DB, WAL/sidecars, attachments and
metadata). Preserve ownership/modes, checksums, config revision and a restorable
copy of the pinned image; separately secure matching SOPS material and recovery
keys. Resume and verify. Rehearse on an isolated copy before upgrades.

To restore, stop again, preserve current data aside, verify checksums and restore
the entire matching directory (0700, 65532:65532), pepper and image/config as
a set. Preload and verify the image digest. Start closed, repeat access checks,
log in, search and compare downloaded attachment bytes. Don't mix DB versions
or point older code at migrated data.
For first-install rollback stop the service and revert the change or select the
previous generation; retain protected data and reserve its IDs. Generation
rollback alone restores neither data nor secrets.
