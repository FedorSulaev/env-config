{
  inputs,
  config,
  pkgs,
  ...
}:
{
  imports = [
    ../../common/utility/host-spec.nix
    ./../common/home-manager/modules/tmux-module/tmux-common.nix
    ./../common/home-manager/common.nix
  ];

  hostSpec = {
    inherit (inputs.env-secrets.stonebark) username;
  };

  home = {
    username = config.hostSpec.username;
    homeDirectory = "/home/${config.hostSpec.username}";
    stateVersion = "26.05";
    sessionVariables = {
      BROWSER = "brave";
      MOZ_ENABLE_WAYLAND = "1";
      NIXOS_OZONE_WL = "1";
    };

    packages = with pkgs; [
      gnome-tweaks
      gnomeExtensions.appindicator
      blanket
      bitwarden-cli
      brave
      chatgpt
      nerd-fonts.jetbrains-mono
      alacritty
      steam
      libreoffice
      evolution
      evolution-ews
      anki-bin
      mpv
      discord
    ];

    file.".config/alacritty/alacritty.toml".source =
      ./../common/home-manager/modules/alacritty-gnome.toml;
  };

  # Override only GNOME's web defaults; leave the user's mimeapps.list writable.
  xdg.configFile."gnome-mimeapps.list".text = ''
    [Default Applications]
    x-scheme-handler/http=brave-browser.desktop;
    x-scheme-handler/https=brave-browser.desktop;
    text/html=brave-browser.desktop;
    application/xhtml+xml=brave-browser.desktop;
  '';

  dconf.settings = {
    "org/gnome/desktop/input-sources" = {
      xkb-options = [ "ctrl:nocaps" ];
    };
    "org/gnome/shell/extensions/appindicator" = {
      legacy-tray-enabled = false;
    };
  };

  programs.firefox = {
    enable = true;
    package = pkgs.firefox-bin;
    profiles.default = {
      isDefault = true;
      # --- imported profile
      id = 0;
      name = "default";
      path = "ep7cfvhx.default";
      # ---
      settings = {
        "browser.tabs.verticalTabs" = true;
        "browser.tabs.verticalTabs.position" = "right";
        "browser.startup.page" = 3;
        "browser.sessionstore.resume_session_once" = false;
        "browser.ctrlTab.sortByRecentlyUsed" = true;
        "gfx.wayland.hdr" = true;
      };
    };
  };
}
