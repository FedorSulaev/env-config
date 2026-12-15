let
  # Read the public pin as data; never import the system flake or follow its other inputs.
  lock =
    if builtins.readFileType ../flake.lock == "regular" then
      builtins.fromJSON (builtins.readFile ../flake.lock)
    else
      throw "expected a direct regular flake.lock";
  pin = lock.nodes.${lock.nodes.${lock.root}.inputs.nixpkgs}.locked;
  source =
    assert pin.type == "github" && pin.owner == "NixOS" && pin.repo == "nixpkgs";
    assert builtins.match "[0-9a-f]{40}" pin.rev != null;
    builtins.fetchTarball {
      url = "https://codeload.github.com/NixOS/nixpkgs/tar.gz/${pin.rev}";
      sha256 = pin.narHash;
    };
  pkgs = import source {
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
