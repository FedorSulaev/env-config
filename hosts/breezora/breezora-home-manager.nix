{ pkgs, ... }:
{
  imports = [
    ./../common/home-manager/common.nix
    ./../common/home-manager/modules/tmux-module/tmux-breezora.nix
  ];

  home = {
    packages = with pkgs; [
      nerd-fonts.jetbrains-mono
      alacritty
      postgresql
      exercism
      nixos-anywhere
      qemu
      awscli2
      jq
      ripgrep
      fd
    ];

    homeDirectory = "/Users/fedorsulaev";
    username = "fedorsulaev";

    file.".config/alacritty/alacritty.toml".source = ./../common/home-manager/modules/alacritty.toml;
  };

  programs.codex.enable = true;

  fonts.fontconfig.enable = true;
}
