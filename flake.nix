{
  description = "Nix Packages repository environment";

  inputs.nixpkgs.url = "https://flakehub.com/f/DeterminateSystems/nixpkgs-weekly/=0.1.1139489";

  outputs =
    {
      self,

      nixpkgs,

      ...
    }:
    let
      inherit (nixpkgs) lib;
      systems = [
        "x86_64-linux"
        "aarch64-linux"
      ];
      forAllSystems = lib.genAttrs systems;
    in
    {
      formatter = forAllSystems (system: nixpkgs.legacyPackages.${system}.nixfmt-rs);

      packages = forAllSystems (
        system:
        let
          pkgs = import nixpkgs {
            inherit system;
            config.allowUnfree = false;
          };

        in
        import ./nix/packages {
          inherit lib pkgs;
        }
      );

      devShells = forAllSystems (
        system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
        in
        {
          default = pkgs.mkShell {
            packages = with pkgs; [
              actionlint
              bash
              cacert
              check-jsonschema
              coreutils
              fd
              findutils
              gawk
              gh
              git
              gnugrep
              jq
              lychee
              nix
              nix-update
              nixfmt-rs
              python3
              shellcheck
              statix
              taplo
              worktrunk
              yq-go
            ];
            env = {
              WORKTRUNK_WORKTREE_PATH = "~/projects/worktrees/{{ repo }}/wt-{{ branch | sanitize }}";
            };
          };
        }
      );

      checks = forAllSystems (
        system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
        in
        (import ./nix/checks {
          inherit pkgs;
          repositoryQuality = self.packages.${system}.repository-quality;
          source = self;
        })
        // lib.optionalAttrs (self.packages.${system} ? devspace) {
          devspace = self.packages.${system}.devspace.tests.runtime;
          lan-mouse = self.packages.${system}.lan-mouse.tests.runtime;
        }
      );
    };
}
