# Stonebark Homebox (LAN HTTPS, one local account)

[Homebox v0.27.1](https://github.com/sysadminsmedia/homebox/releases/tag/v0.27.1),
Docker Hub `0.27.1-rootless`, pinned by Linux amd64 manifest in [homebox.nix](homebox.nix).
Track security releases separately from the four-image matrix. The system Podman
unit runs the app as 65532 with no network or published ports. Nginx connects
through a Unix socket. Like Hermes, the application accepts requests through
Nginx from `192.168.0.0/24`, `127.0.0.1` and `::1` only. **All** clients on
that subnet and local processes can reach login, not just the owner. Use a
unique password stored in a password manager; no SSO or mail recovery is set up.
SQLite, local search and uploads use `/data`. Don't enable invitations, demos,
external lookups, remote attachments or integrations. Don't submit barcodes to
third parties, including from the browser.

## Owner prerequisites and first account

1. Before building for activation, check UID/GID 65532 and the `homebox` names
   are free, no other workload uses that identity, and the paths are new or
   trusted. Back up first. Protect root, system Podman and service UID access
   like the data; never dump the application process environment.
2. In the private `env-secrets` input, add `networking.dns.riverfall.homebox.domain`
   (a unique DNS name only, no scheme or target). Make LAN DNS resolve it directly
   to Stonebark's LAN IPv4 address. The host's own hosts file does not configure
   other devices. Do not route through a proxy or NAT that makes outside traffic
   appear local. Check guest and IoT network isolation first.

   As with Hermes, Let's Encrypt HTTP-01 needs public DNS and the challenge path
   reachable on port 80. The name can be public in certificate logs. Off-LAN
   clients may see a redirect, certificate or denial, not the application. If
   challenge validation is unavailable, stop and plan DNS-01 separately rather
   than opening the backend or weakening the allowlist. No new firewall ports.
3. In the separate private SOPS workflow, set Stonebark `homebox_pepper` to
   32 random bytes encoded as 64 lowercase hex digits, no prefix. This supplies
   `HBOX_AUTH_API_KEY_PEPPER` only inside the container. Generate once securely;
   never print it, put plaintext in Git, Nix or command arguments, or rotate
   on restart. Preserve it for recovery. The **selected** private input must
   include the domain and encrypted key; the unchanged lock doesn't pick up new commits.
   Review any pin and fixture-lock guard updates separately before activation.
4. After owner activation verify the Nginx unit gained supplementary group
   `homebox` (a config reload alone cannot change groups), no login users did,
   `/run/homebox-access` is root:homebox 0710 and unrelated users cannot connect.
   Check readiness as the system administrator, not just unit state:

   ```sh
   sock=/run/homebox-access/socket/api.sock
   curl -q -fsS --noproxy '*' --unix-socket "$sock" http://localhost/api/v1/status
   ```

   Expect socket 0660, health true, demo and allowRegistration false. Verify no
   direct Homebox TCP publication on IPv4 or IPv6. Stop on any mismatch.
5. On an empty instance only, stop `podman-homebox.service` and verify it stopped.
   Do not switch configurations or restart it during setup. In the system Podman
   administrator shell, set `image` to the exact pinned image from `homebox.nix`
   (not a tag). Use a **separate** socket under a fresh root-only directory,
   never the Nginx upstream. Stop if the directory exists or any command fails:

   ```sh
   mkdir -m 0700 /run/homebox-bootstrap &&
   install -d -o 65532 -g 65532 -m 0700 /run/homebox-bootstrap/socket &&
   podman run --rm --timeout=600 --pull=never --network=none --user=65532:65532 --cap-drop=ALL \
     --security-opt=no-new-privileges --read-only --ulimit=core=0:0 --no-healthcheck \
     -v /var/lib/homebox:/data -v /run/homebox-bootstrap/socket:/socket \
     -v /run/secrets/homebox_pepper:/pepper:ro --env HBOX_OPTIONS_ALLOW_REGISTRATION=true \
     --env HBOX_OPTIONS_GITHUB_RELEASE_CHECK=false --env HBOX_OPTIONS_ALLOW_ANALYTICS=false --env HBOX_DEMO=false \
     --env 'HBOX_WEB_HOST=unix?path=/socket/api.sock&mode=660&remove_existing=true' \
     --entrypoint=/bin/sh "$image" -ec '
       p=$(cat /pepper)
       test "${#p}" -eq 64
       case "$p" in *[!0-9a-f]*) exit 1 ;; esac
       export HBOX_AUTH_API_KEY_PEPPER="$p"
       exec /app/api'
   ```

   From a second trusted administrator shell, pipe one JSON object (`name`, `email`,
   `password`) from a secure source into the following command; no shell history,
   tracing or temporary plaintext. Expect HTTP 204.

   ```sh
   curl -q -fsS --noproxy '*' --unix-socket /run/homebox-bootstrap/socket/api.sock \
     -H 'Content-Type: application/json' \
     --data-binary @- -o /dev/null -w '%{http_code}\n' http://localhost/api/v1/users/register
   ```

   Stop the temporary instance immediately, even on failure (ten-minute backstop).
   Confirm exit, remove only its leftover `api.sock` if present and use `rmdir`
   on the two empty bootstrap directories, inner first. Start the normal unit
   and repeat step 4. Never issue group invites. Keep registration disabled.

## Verify and use

On home Wi-Fi, open `https://<homebox-domain>` on the computer and phone.
Require valid TLS, a login prompt, anonymous inventory denial and HTTP 403 for
`POST /api/v1/users/register`. Log in with your Homebox email and password,
verify the sole account and try a sample item and photo (10 MiB request cap).
Check that cellular, guest and non-loopback IPv6 clients outside the allowlist
cannot reach login or the API. If they can, stop Homebox and investigate source
address translation before adding data. No SSH tunnel or new router forward.

## Recovery and rollback

Stop the unit, confirm no writer, and take a consistent encrypted
off-host copy of **all** `/var/lib/homebox` (DB, WAL/sidecars, attachments and
metadata). Preserve ownership/modes, checksums, config revision and a restorable
copy of the pinned image; separately secure matching SOPS material and recovery
keys. Resume and verify. Rehearse on an isolated copy before upgrades.

To restore, stop again, preserve current data aside, verify checksums and restore
the entire matching directory (0700, 65532:65532), pepper and image/config as
a set. Preload and verify the image digest. Start with registration closed, repeat access checks,
log in, search and compare downloaded attachment bytes. Don't mix DB versions
or point older code at migrated data.
For first-install rollback stop the service and revert the change or select the
previous generation; retain protected data and reserve its IDs. Generation
rollback alone restores neither data nor secrets.
