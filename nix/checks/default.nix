{
  pkgs,
  dependencyClosure,
  repositoryQuality,
  source,
  ...
}:

let
  qualityChecks = {
    nix-format =
      pkgs.runCommand "nix-packages-nix-format"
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
    nix-lint = pkgs.runCommand "nix-packages-nix-lint" { nativeBuildInputs = [ pkgs.statix ]; } ''
      cd ${source}
      statix check .
      touch "$out"
    '';
  };
in
qualityChecks
// {
  repository-quality =
    assert repositoryQuality.meta.license.free;
    pkgs.runCommand "repository-quality-check"
      {
        nativeBuildInputs = [
          repositoryQuality
          pkgs.git
          pkgs.jq
        ];
      }
      ''
        export HOME="$TMPDIR/home"
        mkdir -p "$HOME"
        test -f ${repositoryQuality}/share/licenses/repository-quality/LICENSE
        markdown-prose check --root ${source}
        repository-structure classify --root ${source} > structure.json
        jq -e '.contract == "idleforge.repository-structure-conformance/v1" and .structureClass == "meta" and .errors == []' structure.json
        repository-environment inventory --root ${source} > inventory.json
        jq -e '.contract == "idleforge.repository-dependency-inventory/v1"' inventory.json
        touch "$out"
      '';
  validation =
    pkgs.runCommand "nix-packages-validation"
      {
        nativeBuildInputs = [

          pkgs.bash
          pkgs.check-jsonschema
          pkgs.coreutils
          pkgs.fd
          pkgs.findutils
          pkgs.git
          pkgs.jq
          pkgs.nixfmt-rs
          pkgs.shellcheck
          pkgs.statix
          pkgs.yq-go
          pkgs.actionlint
          pkgs.cacert
          pkgs.lychee
          pkgs.python3
          pkgs.taplo
          dependencyClosure
        ];
        src = source;
        IDLEFORGE_DEPENDENCY_CLOSURE = dependencyClosure;
        SOURCE_REVISION = builtins.substring 0 40 (source.rev or source.dirtyRev or "uncommitted");
      }
      ''
        cp -R "$src" source
        chmod -R u+w source
        cd source
        export HOME="$TMPDIR/home"
        mkdir -p "$HOME"
        export VALIDATION_RUNNER=direct
        bash ./scripts/validate
        touch "$out"
      '';
}
