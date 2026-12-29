{ source, system }:
let
  pkgs = import source {
    inherit system;
    config = { };
    overlays = [ ];
  };
in
[
  pkgs.nix
  pkgs.python3
  pkgs.just
  pkgs.nixfmt
  pkgs.statix
  pkgs.deadnix
  pkgs.shellcheck
  pkgs.lua54Packages.luacheck
  pkgs.actionlint
  pkgs.jq
]
++ pkgs.lib.optionals pkgs.stdenv.hostPlatform.isLinux [
  pkgs.coreutils
  pkgs.util-linux
  pkgs.strace
  pkgs.bubblewrap
]
