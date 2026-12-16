{ pkgs, ... }:
{
  home.packages = with pkgs; [
    file
    unar
    poppler
    ffmpegthumbnailer
  ];

  programs = {
    jq.enable = true;
    fd.enable = true;
    ripgrep.enable = true;
    fzf.enable = true;
    zoxide.enable = true;
  };
}
