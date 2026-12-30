# default recipe to display help information
default:
  @just --list

# Inline bootstrap: keep public stdout on fd 3. Only a completed Python
# check writes its name on fd 4, captured afresh by the recipe shell.
m1 := '''python3 -I -B -c 'import sys; sys.path.insert(0, "tools"); import m1; m1.recipe(*sys.argv[1:])' '''

# Parse tracked Nix files without evaluation
parse:
  @exec 3>&1; ok=$({{m1}} parse 4>&1 >&3) && test "$ok" = parse

# Check Nix formatting without rewriting sources
fmt-check:
  @exec 3>&1; ok=$({{m1}} fmt-check 4>&1 >&3) && test "$ok" = fmt-check

# Check Nix with statix and deadnix
lint:
  @exec 3>&1; ok=$({{m1}} lint 4>&1 >&3) && test "$ok" = lint

# Check shell syntax and lint without running the scripts
shell-check:
  @exec 3>&1; ok=$({{m1}} shell-check 4>&1 >&3) && test "$ok" = shell-check

# Run read-only checks, including the PR workflow, stopping at the first failure
static: parse fmt-check lint shell-check
  @exec 3>&1; ok=$({{m1}} workflow 4>&1 >&3) && test "$ok" = workflow

# Explicit local override only; never export the path to the subprocess environment.
archive_cache := 'off'

# Evaluate all four synthetic system outputs
evaluation:
  @exec 3>&1; ok=$({{m1}} evaluation {{quote(archive_cache)}} 4>&1 >&3) && test "$ok" = evaluation

# Build and query the synthetic Stonebark hosts file
linux-integration:
  @exec 3>&1; ok=$({{m1}} linux-integration {{quote(archive_cache)}} 4>&1 >&3) && test "$ok" = linux-integration

# Run static first, then both system gates from one fresh preparation
check: static
  @exec 3>&1; ok=$({{m1}} check {{quote(archive_cache)}} 4>&1 >&3) && test "$ok" = check

update:
  nix flake update

# rebuild darwin flake for the current host
build-breezora:
  sudo darwin-rebuild switch --flake "$HOME/env-config#breezora"

# Build an iso image and create a symlink for qemu usage
build-iso:
  # Clean up the output
  rm -rf result
  nix build --debug --impure "$HOME/env-config#nixosConfigurations.iso.config.system.build.isoImage" --max-jobs 0 --option builders-use-substitutes true && ln -sf result/iso/*.iso latest.iso

# Create resources and run qemu vm to test the iso
run-vm-iso:
  qemu-img create -f qcow2 ./iso-vm-disk.qcow2 10G
  qemu-system-x86_64 \
    -m 2048 \
    -smp 1 \
    -boot d \
    -cdrom ./latest.iso \
    -drive file=./iso-vm-disk.qcow2,if=virtio,format=qcow2 \
    -name test-iso \
    -nic user,model=virtio,hostfwd=tcp::10022-:22 \
    -nographic

ssh-vm-iso:
  ssh -p 10022 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null isouser@localhost

cleanup-vm-iso:
  rm -f ./iso-vm-disk.qcow2

# Install the latest iso to a flash drive
install-iso DRIVE: build-iso
  sudo dd if=$(eza --sort changed result/iso/*.iso | tail -n1) of={{DRIVE}} bs=4M status=progress oflag=sync

# Copy all the config files to the remote host
sync USER HOST PATH PORT:
  rsync -av --filter=':- .gitignore' -e "ssh -l {{USER}} -oport={{PORT}}" . {{USER}}@{{HOST}}:{{PATH}}/env-config

build-system-remote HOST:
  nix build --debug .#nixosConfigurations.{{HOST}}.config.system.build.toplevel \
    --max-jobs 0 --option builders-use-substitutes true --impure

# Run nixos-rebuild on the remote host
build-host HOST PORT:
  NIX_SSHOPTS="-p{{PORT}}" nixos-rebuild --target-host {{HOST}} --use-remote-sudo --show-trace --impure --flake .#"{{HOST}}" switch

# Called by the rekey recipe
sops-rekey:
  cd ../env-secrets && for file in $(ls sops/*.yaml); do \
    sops updatekeys -y $file; \
  done

# Update all keys in sops/*.yaml files in nix-secrets to match the creation rules keys
rekey: sops-rekey
  cd ../env-secrets && \
    (pre-commit run --all-files || true) && \
    git add -u && (git commit -nm "chore: rekey" || true) && git push

