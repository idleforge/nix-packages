{ pkgs, lib, ... }:

let
  repository-quality = pkgs.callPackage ./repository-quality { };
  collection =
    pkgs.runCommand "nix-packages-0.1.0"
      {
        src = ../..;
      }
      ''
        mkdir -p "$out/share/nix-packages"
        cp "$src/release-units.json" "$out/share/nix-packages/release-units.json"
        cp "$src/repository-development.json" "$out/share/nix-packages/repository-development.json"
        cp "$src/.idleforge/repository.yaml" "$out/share/nix-packages/repository.yaml"
        ln -s ${repository-quality}/bin "$out/bin"
      '';
in
{
  inherit repository-quality;
  "nix-packages" = collection;
  default = collection;
}
// lib.optionalAttrs (pkgs.stdenv.hostPlatform.system == "x86_64-linux") {
  devspace = pkgs.callPackage ./devspace.nix { };
  lan-mouse = import ./lan-mouse.nix { inherit pkgs; };
}
