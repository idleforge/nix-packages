{
  pkgs,
  lib,
  inputs,
  ...
}:

{
  repository-quality = pkgs.callPackage ./repository-quality { };
}
// lib.optionalAttrs (pkgs.stdenv.hostPlatform.system == "x86_64-linux") {
  anki-connect-server = pkgs.callPackage ./anki-connect-server.nix { inherit inputs; };
  audezeforlinux = pkgs.callPackage ./audezeforlinux.nix { };
  devspace = pkgs.callPackage ./devspace.nix { };
  lan-mouse = import ./lan-mouse.nix { inherit pkgs; };
}
