{ inputs, ... }:
let
  helpers = import ./shared/lib.nix { inherit inputs; };

  vmDefs = { };

  mkVMImage =
    {
      imageName,
      modules,
      diskSize,
    }:
    let
      vmConfig = helpers.mkNixos modules;
    in
    import "${inputs.nixpkgs}/nixos/lib/make-disk-image.nix" {
      pkgs = helpers.pkgs-linux-x86;
      lib = helpers.pkgs-linux-x86.lib;
      inherit diskSize;
      name = imageName;
      format = "qcow2";
      inherit (vmConfig) config;
    };
in
{
  perSystem = { system, ... }: {
    packages =
      if system == "x86_64-linux" then
        inputs.nixpkgs.lib.mapAttrs' (vmName: def: {
          name = def.imageName or "${vmName}-qcow2";
          value = mkVMImage {
            imageName = def.imageName or "${vmName}-qcow2";
            inherit (def) modules diskSize;
          };
        }) vmDefs
      else
        { };
  };

  flake = {
    homeConfigurations.DevDsk = inputs.home-manager.lib.homeManagerConfiguration {
      pkgs = helpers.pkgs-linux-x86;
      modules = [
        ../hosts/dev-dsk/dev-dsk-home-manager.nix
      ];
      extraSpecialArgs = { inherit inputs; };
    };

    darwinConfigurations = {
      breezora = inputs.nix-darwin.lib.darwinSystem {
        system = "aarch64-darwin";
        pkgs = helpers.pkgs-mac-arm;
        modules = [
          ../hosts/breezora/breezora.nix
          inputs.home-manager.darwinModules.home-manager
          {
            home-manager = {
              useGlobalPkgs = true;
              useUserPackages = true;
              extraSpecialArgs = { inherit inputs; };
              users.fedorsulaev = ../hosts/breezora/breezora-home-manager.nix;
            };
          }
        ];
        inherit inputs;
      };
    };

    nixosConfigurations = {
      iso = helpers.mkNixos [ ../hosts/iso/iso.nix ];
      stonebark = helpers.mkNixos [
        inputs.disko.nixosModules.disko
        inputs.NixVirt.nixosModules.default
        inputs.sops-nix.nixosModules.sops

        inputs.hermes-agent.nixosModules.default
        ../hosts/common/disks/host-disk.nix
        ../hosts/stonebark/stonebark.nix
        ../hosts/stonebark/gatus.nix
        ../hosts/stonebark/homebox.nix
        ../hosts/stonebark/nextcloud-cron.nix
        ../hosts/stonebark/nextcloud-office.nix
        ../hosts/stonebark/restic.nix
        ../hosts/stonebark/hermes.nix
        ../hosts/stonebark/validation.nix
        inputs.home-manager.nixosModules.home-manager
        {
          services.stonebarkBackup = {
            enable = true;
            nightly = true;
          };
          home-manager = {
            extraSpecialArgs = { inherit inputs; };
            useGlobalPkgs = true;
            useUserPackages = true;
            backupFileExtension = "hm-backup";
            users."${inputs.env-secrets.stonebark.username}" = ../hosts/stonebark/stonebark-home.nix;
          };
        }
      ];
    }
    // inputs.nixpkgs.lib.mapAttrs (_name: def: helpers.mkNixos def.modules) vmDefs;
  };
}
