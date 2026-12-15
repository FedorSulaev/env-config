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

## Tool versions

To inspect the selected package versions, including statix (no `--version`):

```sh
./tools/run nix --extra-experimental-features nix-command eval --impure --json \
  --expr 'map (p: [ p.pname p.version ]) (import ./tools/default.nix)'
```
