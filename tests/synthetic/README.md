# Synthetic input contract

From the reviewed checkout root on a trusted, credential-free NixOS test
runner, with an absolute, private `TMPDIR` (mode 0700), trusted PATH and
store, and no open credential descriptors:

```sh
./tools/run python3 -I -B tools/test_synthetic.py
```

Require exit 0, just `"synthetic-v1"` on stdout and empty stderr. The test
checks the original and a minimal copy, including malformed inputs. It needs
unprivileged user/network namespaces, Landlock and tracing one's own child.
Stop if unsupported. On exceptional exit check for live descendants before
removing any retained `schema.*` scratch owned by this run.

The [launcher](../../tools/README.md) provisions tools, not isolation. Each
`nix-instantiate` gets a clean environment, fresh home, separate network
namespace, socket denial and an empty-network-trace requirement. Landlock
allows reads of the store runtime, selected proc/dev files, the four fixture
files and the ISO selector module. Restricted evaluation imports `input/flake.nix`
as an expression with a dummy store, no flakes, registry, locks, IFD or
substitution. This guards against accidental resolution, not malicious code.

`with-input.nix` takes public inputs and a callback. It rejects a preexisting
`env-secrets` and checks these values **before** passing the fixture under
that key. Never pass a resolved production graph. The function alone is not
a sandbox. Keep it out of deployment paths.

| Fields | Public consumers |
| --- | --- |
| `stonebark` | `hosts/stonebark/stonebark.nix` hostSpec and accounts (locked, no keys); `modules/flake-compat.nix` and `stonebark-home.nix` use the username. |
| `breezora` | `hosts/breezora/breezora.nix` hostSpec, not independent Darwin account literals. |
| `iso`, `github`, `networking.ports.tcp.ssh` | `hosts/iso/iso.nix` and `common/users/user-primary.nix`; `iso` and `isouser` select a public filename. No module import or separate key read. |
| `networking.hosts.stonebark`, `networking.dns` | Stonebark networkd, extraHosts, ACME, Nginx and Hermes/Homebox URLs; TEST-NET-1, `.invalid`, scheme-free targets. Homebox needs only `riverfall.homebox.domain`. |
| `outPath`, `sops/test-node.enc.yaml` | Stonebark SOPS file, four environment entries (including web-only SMTP), Homebox pepper and both Restic entries. Inert JSON, not encrypted. |
| `hermes` | `hosts/stonebark/hermes.nix` merges common and profile settings, reads soul plus policy and uses metadata and tool lists. No grants. |

Schema only: no private parity claim, system evaluation, build or runtime test.
