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

## Static Nix checks

Run all three with `./tools/run just parse fmt-check lint`, or name one recipe:

| Recipe | Scope |
| --- | --- |
| `parse` | `nix-instantiate --parse` on every tracked `*.nix`, without evaluating the flakes |
| `fmt-check` | `nixfmt --check` on the same files, never write mode |
| `lint` | statix and deadnix on the same files |

Git's index supplies paths; checks read **working-tree bytes**. Stage new
files and deletions first. Use a stable checkout, trusted tools and PATH, no
recipe overrides or inherited credentials. Each recipe requires both a zero
exit and the requested name on a fresh pipe from the pinned Python process.
Ordinary output alone does not count as completion.

Syntax errors always fail `parse`. Formatting and lint print existing debt but
allow it only on byte-identical files at the same path in the fixed Git base
`4286b1350c4716de98d58fd0720220ecb1dd55b5`. Use a checkout containing that
commit and its trees; a missing base is an error. A touched or renamed file
must pass in full, even if some diagnostics predate the change. Summaries
count failing tool/file pairs, not individual warnings. Recheck the debt with
the same tools when reviewing a pin or lint configuration change.

## Tool versions

To inspect the selected package versions, including statix (no `--version`):

```sh
./tools/run nix --extra-experimental-features nix-command eval --impure --json \
  --expr 'map (p: [ p.pname p.version ]) (import ./tools/default.nix)'
```
