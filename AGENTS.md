# Engineering rules for env-config

This public repository describes personal infrastructure. A declaration is not
proof of what is running. Keep changes small, declarative and limited to the
approved task. Follow [the PR scoping guidelines](CONTRIBUTING.md). These
instructions do not grant access or deployment authority.

## Start at the worktree root

1. Check the objective, acceptance criteria, affected systems and approvals.
   Track substantial work on the `env-config` Kanban board. Stop on a blocked
   dependency or missing approval; do not duplicate an existing assignment.
2. Check `git rev-parse --show-toplevel`, `git status --short --branch`,
   `git worktree list` and `git rev-parse HEAD`. Compare the SHA with the
   approved base and, when authorized, upstream. A tracking ref can be stale.
3. Use a dedicated feature branch and linked worktree. Leave the primary
   checkout and other workers' trees alone. If a provided tree is dirty, stale
   or on the wrong branch, report the mismatch. Use a fresh public clone and
   linked worktree in approved scratch space, or stop if that is not available.
4. Check parent handoffs. Worktrees do not inherit uncommitted changes. Verify
   base, patch digests and order; apply each prerequisite once. Keep the task
   diff separate. Do not reset or clean another worker's checkout.

Worktrees share Git metadata and do not isolate credentials, files or network
access. Use a separate, credential-free test environment for untrusted code.

## Trace the affected outputs

Read [the repository map and recipe warnings](README.md) first. `flake.nix`
imports `modules/flake-compat.nix`. Follow changes to `modules/shared/lib.nix`
through both package sets, including overlays. Preserve the exact output names:

- `nixosConfigurations.stonebark` — Linux workstation and services.
- `nixosConfigurations.iso` — Linux installation and recovery image.
- `darwinConfigurations.breezora` — Apple Silicon with Home Manager.
- `homeConfigurations.DevDsk` — standalone Home Manager on Linux.

Check shared options in `common/utility/host-spec.nix`, shared defaults in
`hosts/common/home-manager/common.nix` and dynamic imports in
`common/users/user-primary.nix`. A filename may be selected at evaluation time.
Treat `bootstrap/flake.nix` and its lock as a separate installation workflow.
Do not change lock files, state versions or image references incidentally.

## Keep validation separate from operations

- Start with the read-only examples in the README. Inspect `justfile` before
  listing recipes. Never infer safety from a recipe name: `build-breezora` and
  `build-host` switch systems. Both `build-breezora` and `build-iso` use
  `$HOME/env-config`, which may not be the current checkout.
- Do not use bootstrap, media, transfer or key-management recipes as tests.
  `install-iso` can overwrite a device; `rekey` can commit and push in another
  repository. The bootstrap disk arguments do not constrain the devices in
  `hosts/common/disks/host-disk.nix`. Stop before any physical disk operation.
- Never read production secret values, decryption keys or personal credentials.
  Private repository access requires explicit scope and an approved interface.
  Read access is not permission to decrypt, execute, modify or publish private
  material. Keep private metadata out of public diffs, logs and test fixtures.
- Do not resolve the live `env-secrets` input for tests. Use only a reviewed
  synthetic input that fails if missing or invalid, with no private fallback.
  If unavailable, stop at static checks and report the gap. Do not loosen
  sandboxing, change agent permissions or request broader access to pass a test.
- Require separate owner authorization for privileged commands, remote changes,
  service operations, activation, disk provisioning, rotation and deployment.
  Never push to `main`. Commit, push a feature branch or open a PR only when
  authorized. Do not self-merge or deploy as part of review.

## Validate and hand off

Review new files as well as staged and unstaged diffs for scope and sensitive
content. Compare static findings with the base. Exercise changed behavior with
a regression test and a failing control where practical. Evaluate affected
outputs explicitly with synthetic inputs. Build on a compatible platform
without activation; test runtime behavior in isolation. Record any test-only
overrides. Linux evaluation of Darwin is not a native Darwin build.

Request independent review of the exact candidate. Recheck changes after
feedback or a base change. For patch handoffs, verify clean replay and reversal
in a disposable tree and attach the patch and manifest to the task.

### Evidence template

- **Scope:** task, branch, base SHA, reviewed commit or patch digest, parent order.
- **Impact:** files, outputs and hosts affected; behavior intended to change.
- **Checks:** commands and results for static checks, evaluation, build and
  runtime separately. Mark skipped checks with reasons; include remaining risks.
- **Release:** review status, outstanding approvals, deployment prerequisites
  and rollback. For stateful changes, include data recovery separately from
  system-generation rollback.
