{
  pkgs,
  inputs,
  ...
}:

{
  anki-connect-server = pkgs.callPackage ./anki-connect-server.nix { inherit inputs; };
  audezeforlinux = pkgs.callPackage ./audezeforlinux.nix { };
  devspace = pkgs.callPackage ./devspace.nix { };
  lan-mouse = import ./lan-mouse.nix { inherit pkgs; };
}
