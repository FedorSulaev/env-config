# Standalone public package, not an input to a host configuration.
{ nixpkgs }:
let
  pkgs = import nixpkgs {
    system = "x86_64-linux";
    config = { };
    overlays = [ ];
  };
  php = pkgs.php83.buildEnv {
    extensions =
      { enabled, all }:
      enabled
      ++ [
        all.apcu
        all.redis
        all.pdo_pgsql
        all.intl
        all.gd
        all.zip
        all.bcmath
        all.gmp
        all.exif
      ];
    extraConfig = "apc.enable_cli=1\nmemory_limit=512M";
  };
  packages = [
    pkgs.python3
    pkgs.postgresql_17
    pkgs.restic
    pkgs.redis
    php
    pkgs.coreutils
    pkgs.bash
  ];
  closure = pkgs.closureInfo { rootPaths = packages ++ [ pkgs.nextcloud35 ]; };
in
assert pkgs.nextcloud35.version == "35.0.4";
pkgs.writeShellScriptBin "rehearse-nextcloud" ''
  exec ${pkgs.coreutils}/bin/env -i TMPDIR="''${TMPDIR:-/tmp}" \
    ${pkgs.python3}/bin/python3 -IB ${./runner.py} ${pkgs.bubblewrap}/bin/bwrap \
    ${closure}/store-paths ${pkgs.lib.makeBinPath packages} ${pkgs.nextcloud35} ${./guest.py} ${../../hosts/stonebark/restore.py} "$@"
''
