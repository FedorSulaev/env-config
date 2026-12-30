# Development tools

From the root of any trusted checkout or linked worktree:

```sh
./tools/run just --list
```

This lists recipes without running them. Replace `just --list` with a command and
its arguments, e.g. `./tools/run shellcheck tools/run`. The launcher runs from
**its own worktree root**, even when called by absolute path from elsewhere.
Relative arguments refer to that root, not the caller's directory. It does not
use `$HOME/env-config` or change the paths in existing recipes.

Bring a working Nix installation with `nix shell` support and standard Unix
utilities. The launcher enables `nix-command` for bootstrap only. It prepends
Nix (including `nix-instantiate`), just, nixfmt, statix, deadnix, ShellCheck
(`shellcheck`), actionlint, jq, Python 3 and Lua 5.4 Luacheck (`luacheck`) to `PATH`.
On Linux it also supplies GNU coreutils, util-linux (including Landlock-capable
`setpriv`), strace and rootless Bubblewrap from the same pin. Other programs and
environment variables are inherited. This is not a sandbox: review the command,
recipes and any lint configuration (including `.luacheckrc`) before use.

`default.nix` reads the root `flake.lock` as JSON and uses only its direct
public NixOS/nixpkgs revision and NAR hash. It does not evaluate either flake,
resolve a branch, update locks, install a profile or create a `result` link.
A cold cache may require the pinned GitHub archive and Nix package downloads
or local builds. A reviewed change to the root nixpkgs pin also changes these
tools; there is no second lock to maintain.

On Stonebark, [the NixOS module](../hosts/stonebark/validation.nix) keeps the
public nixpkgs source, tool derivations and shell outputs (including selected
manuals) in `system.extraDependencies`. It uses the same [package list](packages.nix)
as `./tools/run`, without host overlays, PATH changes or a refresh job. No
change to the launcher command is needed. Retention lasts while a matching
system generation is rooted. After a pin or list change, a separately approved
rebuild and activation are needed to retain the new set. For rollback, use the
previous generation with its matching checkout. This does not cache the public
sources downloaded by the system recipes.

## Static checks

Use `./tools/run just static` to run the four recipes below in order, then
lint the PR workflow, stopping at the first failure. To run a single recipe,
name it instead, e.g. `./tools/run just shell-check`:

| Recipe | Scope |
| --- | --- |
| `parse` | `nix-instantiate --parse` on every tracked `*.nix`, without evaluating the flakes |
| `fmt-check` | `nixfmt --check` on the same files, never write mode |
| `lint` | statix and deadnix on the same files |
| `shell-check` | `bash -n` or `sh -n`, then pinned `shellcheck --norc` with the same dialect, without following external sources |

Git's index supplies paths; checks read **working-tree bytes**. Stage new
files and deletions first. Use a stable checkout, trusted tools and PATH, no
recipe overrides or inherited credentials. Each check requires both a zero
exit and the requested name on a fresh pipe from the pinned Python process.
Ordinary output alone does not count as completion.

The final step requires a single tracked `.github/workflows/check.yml` and
direct files, including any `.github/actionlint.y{a,}ml` configuration. The
pinned actionlint wrapper must exit zero with its complete verbose zero-error
report. Success is silent. Review the report format when changing the tool pin.

Every tracked Nix file must pass, including unchanged files. No Git history
is needed. Missing files, symlinks in their paths, an empty Nix file list,
tool errors and diagnostics all fail the recipe. Since statix silently skips
files named exactly `.nix`, `lint` rejects that name in any directory. Other
hidden names such as `.example.nix` are checked normally. Successful recipes
report the number of files checked. These checks do not evaluate or build a host.

`shell-check` requires Bash and sh on the trusted PATH. It checks tracked
`*.sh` and `*.bash` files (Bash fallback, including tmux fragments) and
extensionless scripts, including hidden names, with a Bash or sh shebang.
It inspects but never runs or sources the scripts. Start the launcher in a
clean environment; the syntax and lint subprocesses receive only PATH and
`LC_ALL=C`. Missing, unreadable, symlinked or ambiguous candidate paths, no
shell inputs, tool failures and diagnostics all fail the check.

Shebangs select the exact basename `bash` or `sh`, directly or after `env`,
optional `-S`, optional `--` and simple `NAME=value` assignments. Split on
spaces and tabs only. Through the command, use ASCII letters, digits and
`_./:+,@%-` (also `=` in assignments). Missing commands, unsupported options,
quotes, escapes and expansions fail. Arguments after the command do not
select a shell. Shell fragments embedded in Nix are not separate files.

## Static check regression tests

Run `./tools/run python3 -I -B tools/test_static.py -v` on Linux with Git,
Bash and sh on PATH. The tests copy the justfile and Python runner into
temporary Git repositories with no commits. They exercise the recipes on
synthetic inputs, including malformed workflows, failing or incomplete tool
wrappers and successful exits without acknowledgement. No host configuration
or bootstrap script is needed. Regression tests run separately from `static`.

## Pull request checks

The [workflow](../.github/workflows/check.yml) uses `./tools/run` to run the same
`just` recipes on the PR merge ref in separate standard GitHub-hosted x64 jobs
(25 minutes each).
`static` runs on `ubuntu-24.04`. Both `evaluation` and `linux-integration` use
`ubuntu-22.04` temporarily to test compatibility after UID mapping failed on
24.04. Decide on a replacement by **1 March 2027**, before the March brownouts.
GitHub [retires Ubuntu 22.04 on 17 April 2027](https://github.com/actions/runner-images/issues/14254).

| Check | Recipe | Evidence |
| --- | --- | --- |
| `env-config / static` | `static` | Nix, shell and workflow checks above |
| `env-config / evaluation` | `evaluation` | Four synthetic derivations, not builds |
| `env-config / linux-integration` | `linux-integration` | Sandboxed synthetic hosts build and files-only lookups, not DNS |

Checkout has read-only contents access and does not persist credentials. Before
any repository command runs, verify the pinned v36 archive against the in-tree
SHA-256 and give the installer only its local file URL. Review both pins together.
Only the installer may create `/nix` with hosted runner privileges. No KVM or
token forwarding. The recipes use a clean environment, not a security sandbox
for untrusted code. Never use a production runner.

Only on these disposable VMs, require a fresh store before installation. After
`nix shell` provisions the tools, the two system jobs use [ci_runtime.py](ci_runtime.py)
to query the pinned Nix closure through the ordinary local store, then compare it
with the immutable query before executing `just`. The ordinary query may update
store metadata. Its exit can make new registrations in the SQLite write-ahead
log visible to immutable readers, but does not guarantee that. Both queries must
succeed and agree. Their output never replaces the evaluator's read-only lookup.
Runner labels are accident guards, not authentication. Never use this helper
on shared or developer stores. Local recipes and the static job need no helper.

Each system job prepares its own store. Cold downloads, namespace restrictions,
tracing, Landlock or sandbox requirements can fail a job; never weaken isolation
or skip a check. Compare job durations and five-second free disk and available
memory samples in the logs. Samples can miss peaks. For local prerequisites,
controls and the combined `check` recipe, see below.

## Screen a candidate Linux runner offline

Before source preparation, run this **standalone** check as the intended
non-root x86_64 Linux user. Use a reviewed checkout, trusted PATH and warm
pinned tools, empty private HOME, private TMPDIR as below, no credentials or
extra descriptors. Verify the direct root lock against `LOCK` as below first.
The launcher can fetch on a cold cache; use a pre-provisioned, disconnected
runner for strictly offline work. From the worktree root:

```sh
env -i HOME="$HOME" TMPDIR="$TMPDIR" PATH="$PATH" \
  nix --extra-experimental-features nix-command shell --offline --max-jobs 0 \
  --option builders '' --file ./tools/default.nix --command python3 -I -B tools/runner.py
```

Require exit 0, only `offline isolation passed` and empty stderr. The existing
synthetic schema suite exercises `unshare -Ucn` (user and network namespaces,
current UID, setgroups denial and current GID), tracing and Landlock. The
shared evaluator then checks a constant against a dummy store with its own
trace controls. The Linux lookup sandbox runs pinned coreutils in rootless
Bubblewrap (user, network, PID, IPC, UTS and mount isolation), requiring an
exact missing-path error and an exact read of the memfd-backed hosts file.

Stop on failure; see the schema labels below. Never change host policy to
pass. Check for descendants and mounts before discarding retained `runner.*`.
Substitute `tools/test_systems.py -v` for `tools/runner.py` above for controls,
including EPERM injected into each mapping write in a temporary schema copy.
Review write order and the exact `ls` diagnostic when updating tools.

This does not change or replace any job. Hosted validation still requires all
three checks on the reviewed merge ref: fresh-store visibility, capacity and
timing, public downloads, four derivations, signed dependencies, the offline
Nix sandbox build and actual files-only lookup controls on the candidate image.

## Offline public source manifest

From a stable, reviewed Linux checkout with a trusted PATH and store, private
`TMPDIR` and no credentials, verify that the root `flake.lock` is a direct
regular file matching `LOCK` in [sources.py](sources.py) **before launching**.
The [launcher](run) reads the lock separately to provision tools; use a warm
cache for offline work. Neither the launcher nor the script is a sandbox.

```sh
./tools/run python3 -I -B tools/sources.py
./tools/run python3 -I -B tools/test_sources.py -v
```

The first command checks the whole lock before parsing, then writes one JSON
manifest only after checking its exact bytes against `GRAPH`. Require exit 0,
empty stderr and the complete matching stdout. `nix-store --store dummy://`
computes paths without a daemon. Nothing is fetched or evaluated by the
projection, and paths do not prove availability or verify source contents.

Only 16 public records and their nine root edges are included. Nested inputs
retain lock references, even to omitted nodes. Never resolve a missing node
by fallback. For any lock change, review the ordered allowlist, edges, pins,
NixVirt mirror and serialized output together before updating either SHA-256
and the regression expectation. Do not regenerate digests on failure.

## Weekly public release review (dry run)

Start on clean, reviewed upstream main with the lock and Linux prerequisites
above, Git on a trusted PATH and no credentials. Check for an open lock PR
first. Run `./tools/run python3 -I -B tools/maintenance.py` to query only the
public release branches of nixpkgs, Home Manager and nix-darwin over HTTPS.
Compare `current` with `head`; equality is a no-op. Use the offline controls
in `./tools/run python3 -I -B tools/test_maintenance.py -v` to test the planner.

Review ancestry and upstream changes, including input declarations. Stop for
divergence, new dependencies, a changed release line or a migration. Check
followers as well as direct consumers; nixpkgs also selects the toolchain.
For one meaningful change, substitute its name and full reviewed head in
`./tools/run python3 -I -B tools/maintenance.py --candidate NAME FULL_REVISION`.
This rechecks the branch and prefetches just that GitHub source into the Nix
store. It never evaluates the root flake, updates the checkout or changes CI.
Require exit zero and a complete JSON report; otherwise discard it.

The report models replacing only the named root input's `locked` pin, holding
all edges fixed. It cannot prove the upstream graph is still compatible. In a
dedicated worktree, independently verify the revision, source hash, timestamp,
edges and projected manifest before accepting the change. Check the resulting
lock against `lock` and projected bytes against `graph`; review both constants
and the independent test expectation together. Reject any other drift. Never
use a blanket update or resolve private inputs. Compare old/new pinned tests,
require independent review and all three PR checks, and document native build
gaps. Revert the coupled change as a unit. Merge and activation stay manual.

## Review a Stonebark Hermes upgrade

Keep Hermes outside the weekly platform update. Verify the release commit and
source hash, review the lock graph and test both packages in isolation. Check
the upstream revision, not just the Nix package version (which can be `0.0.0`).
Merging a pin is not permission to activate it.

- The generated default and named profiles set `plugins.auto_apply: false`.
  This stops scheduled application, not update checks or manual installs. For
  each proposed plugin update, review the exact revision, code, hooks, new
  dependencies and capability changes with the owner before applying it.
  Avoid bulk updates: even an active official plugin may not prompt again.
  Review gateway hooks separately. Capability consent is not isolation.
- Before promotion, compare effective tools, grants and unattended denials per
  profile. Check Webapp authentication and proxy restrictions, scheduled jobs
  and delegation in isolation. Use one-time approvals; on managed installs an
  Always grant can outlive a failed save within the running process. Verify
  each existing profile has writable `cron`, `sessions`, `logs` and `memories`
  directories. Do not assume a fresh named profile is already initialized.
- For a separately authorized rollout, retain the previous generation. Pause
  dispatch, drain workers and stop writers before taking a protected, tested
  snapshot of all profile and shared state, including configuration, plugins,
  queues and SQLite databases with their sidecars. Keep dispatch paused until
  the checks above pass on the new generation.
- On failure, stop writers, preserve the failed state and restore the matching
  generation **and** pre-upgrade snapshot before starting the old code. Check
  database integrity, access and plugin policy again; reconcile queued work
  and external effects before resuming to avoid duplicate actions.

## Prepare a disposable public store (Linux)

Prefer the [system recipes](#local-system-recipes-non-root-x86_64-linux):
they own teardown. Standalone preparation and evaluation are for callers
that manage the store's entire lifetime. Both refuse `cache/scratch` trees:
Hermes' independent age-based cleaner cannot safely retire Nix stores.
Use a private, unswept `TMPDIR` for the offline fixture tests too.

Apply the lock check and trust requirements above **before either command**.
Use warm launcher tools, no credentials or credential descriptors, and an
absolute `TMPDIR` you own (mode 0700, several GiB free). Use a stable, private
scratch tree outside the checkout with no other writers or indirect paths.
Only ASCII letters, digits, `_`, `-` and `.` in path components; no `.` or
`..` components. The store must be a **new immediate child** of `TMPDIR`.

```sh
./tools/run python3 -I -B tools/test_prepare.py -v        # offline controls
./tools/run python3 -I -B tools/prepare.py "$TMPDIR/store" # network required
```

Preparation requests only the 16 reviewed revisions over HTTPS from
`codeload.github.com`. Each request must return 200 directly (no redirects
or retries; 256 MiB compressed limit, 30 s socket timeout, 120 s total per
archive). Run as a separate process: the CLI resets and unblocks `SIGALRM`
so expiry terminates it even if the caller ignores or blocks that signal.
Nix runs offline against private temporary files and a diverted
local store (120 s per command). It checks unpacked hashes, exact paths,
local inventory and contents without executing the sources. Require exit 0,
empty output and a direct, empty `.fixture-store` file with one link inside
the destination. A pending name or two links means incomplete. Never resume,
reuse on failure or treat the marker as protection against later changes.
Discard only your own scratch after confirming ownership and that all users
have exited. The command does not clean up, including on failure.

### Optional local archive reuse

For repeated local preparations only, use an existing dedicated directory you
own (0700, stable trusted ancestors, same path rules as scratch, no aliases,
bind mounts or other writers). Keep it separate from the checkout, `TMPDIR`,
the entire `ENV_CONFIG_FIXTURE_DIR` and **all** disposable or swept trees.
`cache/scratch` paths are refused. Use a local filesystem supporting `flock`,
hard links and directory sync. The tool neither creates nor prunes this directory.

```sh
./tools/run python3 -I -B tools/test_archive_cache.py -v  # fake HTTP, tiny real Nix imports
# Choose a recipe (also evaluation or linux-integration) or manage a store yourself:
ENV_CONFIG_FIXTURE_DIR="$fixture_dir" ./tools/run just --set archive_cache /absolute/private/cache check
./tools/run python3 -I -B tools/prepare.py "$TMPDIR/store" --archive-cache /absolute/private/cache
```

Only an explicit `just` override (default `off`, not an environment variable)
passes `--archive-cache` to preparation. No other stage gets that option.
Ordinary preparation and CI remain uncached. A warm cache removes archive
requests, not the need for the signed Linux build dependencies or launcher tools.

A previous Nix store can contain mutable state and unrelated paths.
Instead, keep only compressed public archives keyed by repository, revision,
NAR hash and fixed path. A changed pin misses independently. On a hit, check
the compressed SHA-256 during the private copy; it detects damage but grants
no trust. Nix still unpacks with the expected hash in a fresh store and the
same exact result, inventory and verification checks apply. Also check the
physical inventory before marking a cached preparation complete.

A single nonblocking directory lock serializes archive access. Each miss uses
the same one-shot HTTPS request. Publish each file without replacement only
after its Nix hash and path match. Earlier validated pins survive a later
failure, **not** a reusable store. Stop on 429; no automatic retry or fallback.

Allow up to 32 files and 1 GiB total compressed data, including pending data
(256 MiB per archive), **in addition** to normal scratch requirements. Old
pins count until retired. On contention stop; on corruption, unexpected files,
`.pending`, storage failure or capacity exhaustion, stop and inspect offline.
After confirming ownership and no users, set aside the entire directory and
select a new empty one for a separately authorized run. Never repair in place
or clear shared data. To roll back, omit the flag; no cache migration or host
change is required.

## Evaluate DevDsk, Stonebark, the ISO or Breezora offline (x86_64 Linux)

Use the same stable, credential-free checkout, private `TMPDIR` and **fresh**
store as above. Check the lock before launching and stage new files first.
Require the [isolated schema check](../tests/synthetic/README.md), a warm
launcher, Git and local read-only access to the pinned Nix runtime closure.
Tested on NixOS with Nix 2.35.6. Stop if isolation is unavailable.

```sh
./tools/run python3 -I -B tools/test_devdsk.py -v
# Choose one per freshly prepared store:
./tools/run python3 -I -B tools/devdsk.py "$TMPDIR/store"
./tools/run python3 -I -B tools/devdsk.py "$TMPDIR/store" stonebark
./tools/run python3 -I -B tools/devdsk.py "$TMPDIR/store" stonebark-hosts
./tools/run python3 -I -B tools/devdsk.py "$TMPDIR/store" iso
./tools/run python3 -I -B tools/devdsk.py "$TMPDIR/store" breezora
```

Each evaluator invocation consumes its store. It checks the public inventory and
contents, stages tracked working files (root outputs only, no locks or key),
and supplies only local pinned trees and `with-input.nix`. Each evaluation
uses a fresh home, Landlock, a network namespace, socket denial and an empty
network trace. Require exit 0, empty stderr and one JSON line with the selected
`target` (default `DevDsk`), local `drvPath` and `system` (`aarch64-darwin`
for `breezora`, `x86_64-linux` otherwise).

- `DevDsk` forces `homeConfigurations.DevDsk.activationPackage` and requires
  the exact wrong-platform rejection.
- `stonebark` forces `nixosConfigurations.stonebark.config.system.build.toplevel`
  for `test-node` with Nginx, Hermes and Podman enabled. It checks Podman DNS,
  Nextcloud's PostgreSQL and Redis host names and startup dependencies, a matching
  database name and empty database and Redis `ports` lists. It requires `forceSSL`
  on `budget.example.invalid`, then checks that expecting `false` fails for
  exactly that reason. Neither control changes the host configuration.
  The ingress check covers TLS, ACME, the default rejection, WebSockets and
  exact root-location directives (including the Hermes and Homebox allowlists and final denies).
  [Homebox](../hosts/stonebark/homebox.md) uses a Unix socket, no TCP target.
  Run `./tools/run python3 -I -B tools/test_devdsk.py -k stonebark` for local
  declaration and mutation tests without a prepared store.

  Actual Budget and Nextcloud keep their public HTTPS names. Each service's
  private `networking.dns.riverfall` target supplies both the Nginx upstream
  and the host side of the Podman mapping. Use distinct `127.0.0.1:PORT`
  targets (decimal ports 1–65535 without leading zeros). Container ports stay
  fixed by the images. Tests use synthetic targets and vary both host ports.
  Hermes keeps its own target. Loopback does not isolate local processes. These checks
  do not prove network reachability, trusted-proxy behavior or runtime isolation.
  Before rollout, confirm no direct clients and plan for container restarts.
  After authorized activation, verify both HTTPS clients, the Hermes restriction
  and that neither backend port is reachable off-host over IPv4 or IPv6.
  Roll back Nginx and both mappings together; reverting restores broader binds.

  **Nextcloud background jobs (Stonebark).** Run the offline command, guard and
  lock tests with `./tools/run python3 -IB tools/test_nextcloud_cron.py`.
  Before separately authorized activation, confirm AJAX mode, record the last
  run time and rule out competing timers, crontabs, sidecars and external
  Webcron calls. Check for pending upgrades or maintenance. Retain the previous
  generation and a tested recovery point. Before activation, pause new AJAX
  job requests and drain existing jobs; keep requests paused until Cron mode
  is confirmed. The timer may fire immediately if uptime exceeds five minutes.

  `nextcloud-cron.timer` schedules a non-overlapping job every five minutes.
  It never starts a stopped container. Both `occ status` and `cron.php` target
  the same inspected full container ID, not a replacement by name. Each probe
  (unit state, container inspection, status) has a 30-second deadline and a
  16 KiB stdout limit. The writer has 10 minutes; systemd enforces a 12-minute
  start timeout for the whole oneshot. These deadlines bound the host clients,
  not PHP inside the container. The first successful CLI `cron.php`
  run as `www-data` automatically selects Cron; no configuration script is
  needed. See [Nextcloud rollout gates](../hosts/stonebark/nextcloud.md)
  for the maintenance window, phone region and HTTPS policy before activation.
  After activation, inspect `systemctl list-timers nextcloud-cron.timer` and
  `journalctl -u nextcloud-cron.service` locally. Confirm Cron in Administration
  settings and verify the last-run timestamp advances on **two** successive
  ticks. In the container as `www-data` in `/var/www/html`, run
  `php -d apc.enable_cli=1 occ config:app:get core lastcron`.
  A successful unit can also mean a skip: stopped/transitioning, maintenance,
  upgrade pending or busy. Investigate failures or a stale timestamp privately.

  Stonebark schedules [backups](../hosts/stonebark/restic.md) at 06:17 local.
  Preparation waits for the entire tick within its existing 15-minute timeout;
  ticks skip while it holds the lock on `/var/lib/nextcloud`. Drain other
  writers separately.

  **Interrupted jobs.** Before `occ status`, the root service exclusively creates
  `/run/stonebark-nextcloud-cron.inflight` and keeps it through `cron.php`.
  The service removes its marker after `cron.php` succeeds. If `occ status`
  exits successfully but reports maintenance or a pending upgrade, the service
  clears the marker and skips the writer. Invalid status data after a successful
  exit also clears the marker but fails the tick.

  An overflow, timeout, interruption, nonzero exit or other unconfirmed completion
  of either exec leaves the marker blocking ticks and backup preparation. It
  survives service restarts, not a host reboot. Never clear a leftover marker
  automatically or based on age. For recovery the owner must pause the timer,
  prevent manual and scheduled retries of both jobs, and verify that
  neither the host launcher nor any `occ` or `cron.php` worker remains,
  including in a previously targeted container.
  Only then may the owner remove the marker and allow retries. If unsure,
  leave it in place.

  To roll back with approval, stop the timer, let the job finish,
  restore the previous generation and select AJAX again in Administration
  settings. Verify the mode and absence of the timer. Switching generations
  does not undo completed jobs or restore application data.

  **Stonebark dashboard.** On activation Gatus listens only on `127.0.0.1`
  (NixOS default port `8080`). Check for a port conflict before switching.
  Open `http://127.0.0.1:8080/` locally. From an existing SSH client with
  forwarding permitted, run `ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:18080:127.0.0.1:8080 stonebark`
  using your usual host alias, then visit `http://127.0.0.1:18080/` there.
  Close the tunnel when finished. Local users can see the dashboard; there
  is no login, LAN listener, reverse proxy, notification route or disk history.

  Every five minutes Gatus checks the existing HTTPS names through local host
  resolution, not external DNS or WAN reachability. It verifies TLS and flags
  certificates with 14 days or less remaining. It checks Actual's health,
  Nextcloud's readiness flags and the Hermes 302 without following redirects.
  Homebox must return HTTP 200 at `/api/v1/status` with `health` true and
  `demo` and `allowRegistration` false. This checks the API and signup policy,
  not SQLite or an authenticated session. Keep using `tools/stonebark_health.py` manually for
  the stricter redirect check, systemd units and storage. This host cannot
  report its own outage. After an approved switch verify the listener and
  all four results; investigate failures without weakening TLS or access
  controls. Revert the module change and switch back to remove the dashboard.
- `stonebark-hosts` selects `nixosConfigurations.stonebark.config.environment.etc.hosts.source`.
  For `test-node`, `networking.extraHosts` must map `budget`, `files`, `agent` and `homebox`
  under `example.invalid` to `192.0.2.10`. Expecting the wrong address `192.0.2.21`
  instead must fail with the exact mismatch. Only this record adds `output`
  (hosts), `stdenvNoCC` and `getent` (Stonebark packages). These are expected
  store paths, not realized files. No hosts file is installed or queried.
- `iso` forces `nixosConfigurations.iso.config.system.build.isoImage`. Only in
  the fixture, an empty file replaces the SSH key and `extendModules` forces
  the whole `environment.etc.isoBuildTime` entry to `1970-01-01_00-00-00`
  to avoid the clock and import from derivation. It checks that timestamp,
  the guest agent, SSH port 52222 and `zstd -Xcompression-level 3`, then
  requires the exact rejection for expecting level 4. Only the positive ISO
  evaluation must emit the pinned installer's exact warning about overlapping
  root password options. Any change to that warning requires review.
- `breezora` forces `darwinConfigurations.breezora.system` on Linux. Only in
  the fixture, `extendModules` aligns the Home Manager username and home with
  `fixturemac` and `/Users/fixturemac`. It checks `test-mac`, global packages,
  distributed builds, state version 5 and one declared builder. The positive
  case defaults its missing `hostName` to `builder.example.invalid`. The
  automatic `breezora-unfilled` control keeps the identity override but omits
  that default and requires the exact missing `nix.buildMachines` entry 1
  `hostName` error. The declaration in `hosts/breezora/breezora.nix` remains
  incomplete. No builder is contacted; this is not native Darwin validation.

No build, activation or runtime test. Discard your store and `devdsk.*` scratch
only after all users have exited, including on failure or timeout.

## Evaluate all four outputs from one preparation (non-root x86_64 Linux)

Use the same lock, warm tools and private scratch prerequisites above. Run
`prepare.py` once. Keep its fresh store idle and unchanged throughout:

```sh
./tools/run python3 -I -B tools/test_evaluations.py  # offline controls
./tools/run python3 -I -B tools/evaluations.py "$TMPDIR/store"
```

Require exit 0, empty stderr and exactly four JSON lines as above, in order:
`DevDsk`, `stonebark`, `iso`, `breezora`. The runner checks the isolated
schema first, then repeats the full single-target checks and negative controls
in independent copies. It removes each copy before starting the next, so the
reported derivations are no longer available. The original store is still
fresh for the separate `linux_hosts.py` check below.

Budget for two full stores plus evaluation scratch (allow 6 GiB and 700,000
free inodes before preparation, even with copy-on-write). GNU cp can fall
back to ordinary copies. Allow 300 seconds per copy and 600 per Python child.
The CLI requires Linux child subreaper support. On failure stop; check for
retained `evaluation.*` and `schema.*` scratch and confirm all users have
exited before discarding anything. Never use host GC.

## Build and query the synthetic hosts file (non-root x86_64 Linux)

Use the same prerequisites, including the lock and isolated schema checks,
with a **fresh** prepared store. Run this instead of evaluating separately.
Allow a few GiB of scratch and 2 GiB RAM. Require local Nix sandboxing,
rootless Bubblewrap, nested namespaces, memfd and access to the signed cache.
Do not relax isolation or trust settings if a check fails.

```sh
./tools/run python3 -I -B tools/test_linux_hosts.py  # offline controls
./tools/run python3 -I -B tools/linux_hosts.py "$TMPDIR/store"
```

After isolated `stonebark-hosts` evaluation, copy only the `stdenvNoCC` and
`getent` closures from `https://cache.nixos.org` into that store. Verify their
signatures and build only the evaluated hosts file and its small dependencies
offline (sandbox required, one job/core, no links). Each `getent -s files hosts`
gets a fresh network-isolated root with only the resolver closure and read-only
hosts data. Require exit 0, empty stderr, the evaluation record, build path,
absent (exit 2) and wrong-IP budget controls, and `192.0.2.10` for budget,
files, agent and homebox under `example.invalid`. No DNS, services, boot or installation.

Allow 120 seconds per Nix command and five per lookup. Only discard the
consumed store and `devdsk.*` and `linux.*` scratch after verifying all
users exited, especially after failures or timeouts. Never use host GC.

## Local system recipes (non-root x86_64 Linux)

**For Hermes or another swept workspace**, set `ENV_CONFIG_FIXTURE_DIR` for
the recipe to an existing empty, user-owned mode 0700 directory on a local
filesystem, outside checkouts, job workspaces, scheduled cleanup and caches.
Use the same directory for all participating runs. No other writers, mount
aliases or external consumers; require trusted ancestors and working `flock`.
Bootstrap files may stay in `TMPDIR`. Example with an approved directory:

```sh
ENV_CONFIG_FIXTURE_DIR="$fixture_dir" ./tools/run just check
```

The system stage locks that directory without waiting, refuses any leftover
entry and creates one private `systems.*` child. Only that child is removed,
after the last consumer exits, including on ordinary validation failures.
Teardown checks for descendants, root identity and mounts, makes directories
writable without following symlinks, then verifies removal. The original
validation failure remains a failure. A busy directory, interruption, unsafe
teardown or `KEEP_TEST_ARTIFACTS=1` can leave a retained run and a nonzero
result. Stop and investigate; do not rotate directories, retry automatically
or let a scheduled job reclaim it. A hard kill cannot guarantee teardown.
The lock coordinates cooperating suites, not external processes.

Without this setting the recipes still use private `TMPDIR` outside
`cache/scratch` and retain failed runs for inspection as before. Standalone
commands do not use `ENV_CONFIG_FIXTURE_DIR` or the recipe lock.

Before launching, check the direct root lock as above. Use warm tools, a
stable trusted checkout and PATH, no credentials or extra descriptors, and
private absolute `TMPDIR` as for preparation. Allow 6 GiB free and 700,000
inodes. The isolation and network requirements above still apply. Choose one:

```sh
./tools/run just evaluation         # four offline evaluations after preparation
./tools/run just linux-integration  # synthetic hosts build and files-only lookups
./tools/run just check              # static, then both system gates in order
```

Each invocation checks the isolated schema before preparing the 16 public
pins once. All are downloaded unless you opt into [local archive reuse](#optional-local-archive-reuse).
`test_synthetic failed` reports only a fixed stage or `unknown`,
not child output. For `unshare -Ucn`, `namespace denied` (EPERM) and
`namespace creation` refer to the combined namespace request. `uid mapping`,
`setgroups` and `gid mapping` refer to current-ID setup via `/proc/self`;
`child exec` means launching strace failed. Unrecognized unshare diagnostics
report `unshare unknown`. These labels identify diagnostic signatures, not
which namespace or policy is responsible. `network trace` means missing,
invalid or nonempty evidence, not proof of network access.
`check` evaluates in copies before integration consumes the original.
Require exit 0, empty stderr and the complete reports above. Allow ten minutes
for preparation, thirty for evaluation and fifteen for integration. Success
removes private scratch, including build outputs. On failure check the
selected parent for `systems.*`;
never reuse it. Confirm all users and mounts are gone before discarding it.
Do not retry rate-limited downloads. For offline dispatch and failure tests,
run `./tools/run python3 -I -B tools/test_systems.py`. These use temporary CLI
stand-ins and real rootless Bubblewrap with the pinned coreutils closure.

### Reading a failed system gate

`evaluation`, `linux-integration` and the system phase of `check` report
`M1 failed: GATE M1D1 TARGET OPERATION REASON TRACE`. The gate is the recipe;
`-` means no target or no trace classification. For example,
`evaluation M1D1 DevDsk verify stderr valid` means that the store verification
exited zero with unexpected stderr and the network trace passed. It does not
identify the warning. `invalid` in the trace field means missing, unsafe or
nonempty evidence, not proof of network use. With an invalid trace, `stderr`,
`exit` and `signal` describe the observed process, not a separate contract
failure. Even the expected ISO warning (`positive stderr invalid`) or exit 1
from a rejection control (`negative exit invalid`) cannot pass without a valid
trace. `runtime` is the closure query before isolation.
`positive` and `negative` distinguish the requested evaluation
from its mandatory rejection control. The Linux gate continues through signed
dependencies, build, closure and lookup controls only on successful evaluation.

Reasons include `launch`, `timeout`, `signal`, `exit`, `stderr`, `invalid`
(contract mismatch), `io` and `unknown`. A wrapper operation such as
`evaluations` or `linux_hosts` describes its process boundary, not a Nix exit.
The initial schema and archive HTTP 429 labels above remain special cases.
The second schema can report the same fixed stages with spaces replaced by
hyphens. No label allows success or retry. A killed process may leave no label.

Only an expected wrapper with exit 1, empty stdout and one exact, bounded
failure record can supply inner detail. Never forward child output as a record.
The limit is on diagnostics, not process capture. Do not upload retained scratch.
The private directory remains under the original `TMPDIR` (`systems.*`).
These rules do not redact standalone local tool invocations or static lint logs.
Run `./tools/run python3 -I -B tools/test_systems.py` for offline fault checks.

## Tool versions

To inspect the selected package versions, including statix (no `--version`):

```sh
./tools/run nix --extra-experimental-features nix-command eval --impure --json \
  --expr 'map (p: [ p.pname p.version ]) (import ./tools/default.nix)'
```
