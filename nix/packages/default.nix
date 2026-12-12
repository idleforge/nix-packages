{ pkgs, lib, ... }:

{
  repository-quality = pkgs.callPackage ./repository-quality { };
}
// lib.optionalAttrs (pkgs.stdenv.hostPlatform.system == "x86_64-linux") {
  devspace = pkgs.callPackage ./devspace.nix { };
  lan-mouse = import ./lan-mouse.nix { inherit pkgs; };
}
