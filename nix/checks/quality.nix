{ pkgs, source }:

{
  nix-format =
    pkgs.runCommand "nix-format"
      {
        nativeBuildInputs = [
          pkgs.bash
          pkgs.fd
          pkgs.nixfmt-rs
        ];
      }
      ''
        bash ${source}/scripts/nixfmt-check ${source}
        touch "$out"
      '';

  nix-lint = pkgs.runCommand "nix-lint" { nativeBuildInputs = [ pkgs.statix ]; } ''
    cd ${source}
    statix check .
    touch "$out"
  '';
}
