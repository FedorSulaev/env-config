# Import output functions only. Resolve follows from the projected public root.
negative:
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
    drv = home.activationPackage;
    inherit (home.config) programs;
    expected = if negative then "wrong-platform" else "x86_64-linux";
  in
  assert drv.type == "derivation";
  assert programs.tmux.enable && programs.tmux.prefix == "C-s";
  assert programs.home-manager.enable && programs.direnv.nix-direnv.enable;
  assert drv.system == expected || throw "DevDsk: expected ${expected}, got ${drv.system}";
  assert builtins.match "/nix/store/[^/]+[.]drv" drv.drvPath != null;
  {
    target = "DevDsk";
    inherit (drv) system drvPath;
  }
)
