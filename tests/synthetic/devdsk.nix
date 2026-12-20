# Import output functions only. Resolve follows from the projected public root.
target: negative:
let
  graph = builtins.fromJSON (builtins.readFile ./public.json);
  resolve =
    edge:
    if builtins.isString edge then
      edge
    else
      builtins.foldl' (
        id: name:
        let
          links = if id == "root" then graph.root else graph.nodes.${id}.inputs;
        in
        resolve links.${name}
      ) "root" edge;
  edges = builtins.mapAttrs (_: edge: nodes.${resolve edge});
  nodes = builtins.mapAttrs (
    _: node:
    let
      src = builtins.fetchTree {
        type = "path";
        inherit (node) path narHash;
      };
      inputs = edges node.inputs;
      outputs = (import (src + "/flake.nix")).outputs (inputs // { inherit self; });
      sourceInfo = src // {
        inherit (node) rev lastModified lastModifiedDate;
        shortRev = builtins.substring 0 7 node.rev;
      };
      self =
        outputs
        // sourceInfo
        // {
          inherit inputs outputs sourceInfo;
          _type = "flake";
        };
    in
    self
  ) graph.nodes;
in
assert !(builtins ? currentTime);
assert target == "DevDsk" || target == "stonebark";
(import ./with-input.nix) (edges graph.root) (
  checked:
  let
    inputs = checked // {
      inherit self;
    };
    outputs = (import ../../flake.nix).outputs inputs;
    self = outputs // {
      inherit inputs outputs;
      outPath = ../..;
    };
    home = outputs.homeConfigurations.DevDsk;
    stone = outputs.nixosConfigurations.stonebark.config;
    drv = if target == "DevDsk" then home.activationPackage else stone.system.build.toplevel;
    inherit (home.config) programs;
    expected = if target == "DevDsk" && negative then "wrong-platform" else "x86_64-linux";
    tls = stone.services.nginx.virtualHosts."budget.example.invalid".forceSSL;
  in
  assert
    if target == "DevDsk" then
      programs.tmux.enable
      && programs.tmux.prefix == "C-s"
      && programs.home-manager.enable
      && programs.direnv.nix-direnv.enable
    else
      stone.hostSpec.hostName == "test-node"
      && stone.services.nginx.enable
      && stone.services.hermes-agent.enable
      && stone.virtualisation.podman.enable
      && (
        tls == !negative
        || throw "stonebark: expected forceSSL=${builtins.toJSON (!negative)}, got ${builtins.toJSON tls}"
      );
  assert drv.type == "derivation";
  assert drv.system == expected || throw "${target}: expected ${expected}, got ${drv.system}";
  assert builtins.match "/nix/store/[^/]+[.]drv" drv.drvPath != null;
  {
    inherit target;
    inherit (drv) system drvPath;
  }
)
