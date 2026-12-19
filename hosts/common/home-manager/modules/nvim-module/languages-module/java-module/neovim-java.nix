{ pkgs, utility, ... }:
{
  imports = [
    ./jdtls-module/jdtls.nix
  ];

  programs.java = {
    enable = true;
    package = pkgs.jdk21_headless;
  };

  programs.neovim = {
    extraPackages = with pkgs; [
      lombok
      vscode-extensions.vscjava.vscode-java-debug
      vscode-extensions.vscjava.vscode-java-test
    ];
    plugins = with pkgs.vimPlugins; [
      (nvim-treesitter.withPlugins (
        plugins: with plugins; [
          tree-sitter-java
        ]
      ))
      {
        plugin = nvim-dap;
        type = "viml";
        config = utility.toLuaFile ./dap-java.lua;
      }
      {
        plugin = conform-nvim;
        type = "viml";
        config = utility.toLuaFile ./conform-formatters-java.lua;
      }
    ];
  };

  home = {
    packages = with pkgs; [
      gradle
      maven
      google-java-format
      jdt-language-server
    ];

    file = {
      ".lombok/lombok.jar".source = "${pkgs.lombok}/share/java/lombok.jar";
      ".java-debug/java-debug.jar".source =
        "${pkgs.vscode-extensions.vscjava.vscode-java-debug}/share/vscode/extensions/vscjava.vscode-java-debug/server/com.microsoft.java.debug.plugin-0.50.0.jar";
      ".java-test/java-test.jar".source =
        "${pkgs.vscode-extensions.vscjava.vscode-java-test}/share/vscode/extensions/vscjava.vscode-java-test/server/com.microsoft.java.test.plugin-0.40.1.jar";
    };
  };
}
