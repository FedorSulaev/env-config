# env-config

NixOS, nix-darwin and Home Manager configurations for a personal environment.
These are declarations, not an inventory of running machines. For local work,
start with [the engineering rules](AGENTS.md). **Do not use the build recipes
as tests:** two of them switch systems.

## Root configurations

[The root flake](flake.nix) declares inputs and platforms. Its flake-parts
[module](modules/flake-compat.nix) assembles these case-sensitive outputs:

- `nixosConfigurations.stonebark` — `x86_64-linux` [workstation and service host](hosts/stonebark/stonebark.nix), with Home Manager, Disko, SOPS and [Hermes](hosts/stonebark/hermes.nix).
- `nixosConfigurations.iso` — `x86_64-linux` [installation and recovery image](hosts/iso/iso.nix) with Home Manager. Its timestamp uses `builtins.currentTime`; pure evaluation cannot supply that value.
- `darwinConfigurations.breezora` — `aarch64-darwin` [Apple Silicon system](hosts/breezora/breezora.nix) with [integrated Home Manager](hosts/breezora/breezora-home-manager.nix).
- `homeConfigurations.DevDsk` — `x86_64-linux` [standalone Home Manager environment](hosts/dev-dsk/dev-dsk-home-manager.nix), not a NixOS host.

[Package helpers](modules/shared/lib.nix) apply overlays to both platforms and
provide `mkNixos`. [Host options](common/utility/host-spec.nix) define `hostSpec`.
Stonebark, Breezora and DevDsk share [Home Manager defaults](hosts/common/home-manager/common.nix)
for tools including Zsh, Neovim and Yazi. The ISO follows a different path:
[primary user setup](common/users/user-primary.nix) selects a module by host and
username. The [ISO user module](hosts/iso/users/isouser.nix) imports
[core settings](common/core/core.nix). Check dynamic imports before deleting files.

## Local checks without private inputs

From the verified worktree root, with Git, just, Nix (`nix-instantiate`), Bash
and jq on PATH, inspect the [justfile](justfile) and run these checks individually.
Stop on failure. `just --list` lists recipes without running one.

```sh
git status --short --branch
git diff --check
git diff --cached --check
just --list
nix-instantiate --parse flake.nix >/dev/null
nix-instantiate --parse modules/flake-compat.nix >/dev/null
nix-instantiate --parse bootstrap/flake.nix >/dev/null
bash -n bootstrap/bootstrap.sh
jq -e 'type == "object"' flake.lock >/dev/null
jq -e 'type == "object"' bootstrap/flake.lock >/dev/null
```

These are spot checks: the diff checks omit untracked files, parsing does not
follow imports, and JSON syntax does not verify dependencies. The root flake
references the private SSH input `env-secrets`. Even flake inspection can try
to resolve it. Do not fetch it or use production credentials for validation.
Without a reviewed synthetic replacement that prevents private fallback, stop
at static checks.

## What the recipes actually do

The `default` recipe delegates to the listing. The other recipes below are
operations, not local checks. They require separate approval. In particular,
`$HOME/env-config` can select a different checkout even inside a worktree.

- **Activation:** `build-breezora` switches the local Darwin system from `$HOME/env-config`; `build-host` switches a remote NixOS host with remote privilege escalation.
- **Inputs and builds:** `update` updates flake inputs and can rewrite the lock. `build-system-remote` requests an impure NixOS build with local jobs disabled, not a switch. It can use configured builders.
- **Media:** `build-iso` removes `result`, builds impurely from `$HOME/env-config` and links `latest.iso`. `install-iso` depends on it and can overwrite the selected drive with privileged `dd`.
- **VM operations:** `run-vm-iso` creates a disk and starts QEMU with SSH port forwarding. `ssh-vm-iso` connects without strict host key checking. `cleanup-vm-iso` deletes the VM disk.
- **Transfer and keys:** `sync` copies files over SSH. `sops-rekey` updates recipients in `../env-secrets`; `rekey` depends on it and can commit and push in that other repository.

## Bootstrap is separate and unsafe to run as-is

[The bootstrap flake](bootstrap/flake.nix) has its own [lock](bootstrap/flake.lock)
and installation presets `personalapps`, `testlab`, `test` and `stonebark`.
They are not additional root outputs. [The bootstrap script](bootstrap/bootstrap.sh)
can install remotely, change keys, copy repositories, switch systems and publish changes.

**Disk selection conflict:** all four presets pass `/dev/vda` and zero swap,
but the selected [disk module](hosts/common/disks/host-disk.nix) ignores those
arguments and declares `/dev/nvme0n1`, `/dev/sda` and `8G` of swap. The root
Stonebark configuration also imports this module. Do not rely on the preset to
limit writes. Resolve the mismatch, verify device identities and recovery plans,
and rehearse with disposable virtual disks before requesting any physical operation.
