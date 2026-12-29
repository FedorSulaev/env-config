{ inputs, pkgs, ... }:
let
  # Same public source as tools/default.nix, already available in offline evaluations.
  source = inputs.nixpkgs.outPath;
  tools = import ../../tools/packages.nix {
    inherit source;
    inherit (pkgs.stdenv.hostPlatform) system;
  };
  shellPaths =
    tool:
    # Keep the derivation as a path, not a request to build every intermediate output.
    [ (builtins.unsafeDiscardOutputDependency tool.drvPath) ]
    ++ (
      if tool.outputSpecified or false then
        [ tool.outPath ]
      else
        map (name: tool.${name}.outPath) (tool.meta.outputsToInstall or tool.outputs)
    );
in
{
  system.extraDependencies = [ source ] ++ builtins.concatMap shellPaths tools;
}
