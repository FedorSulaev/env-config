{ ... }:
{
  imports = [
    ./../common/home-manager/common.nix
    ./../common/home-manager/modules/tmux-module/tmux-dev-dsk.nix
  ];
  home = {
    homeDirectory = "/home/fssulaev";
    username = "fssulaev";
    sessionPath = [
      "$HOME/.toolbox/bin"
    ];
  };
}
