{
  description = "Nix Packages repository environment";

  inputs.nixpkgs.url = "https://flakehub.com/f/DeterminateSystems/nixpkgs-weekly/=0.1.1132319";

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
      developmentTools =
        system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
          tools = {
            inherit (pkgs)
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
              nixfmt-rs
              shellcheck
              statix
              taplo
              worktrunk
              yq-go
              ;
            python3 = import ./nix/checks/development-python.nix { inherit pkgs; };
          };
          closure =
            pkgs.linkFarm "nix-packages-development-tools-${builtins.hashFile "sha256" ./flake.lock}"
              (lib.mapAttrsToList (name: path: { inherit name path; }) tools);
        in
        {
          packages = builtins.attrValues tools;
          inherit closure;
        };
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

      lib.releaseProducts = import ./nix/packages/graph.nix {
        inherit lib;
        inherit (self) packages;
      };

      devShells = forAllSystems (
        system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
          development = developmentTools system;
        in
        {
          default = pkgs.mkShell {
            packages = development.packages ++ [ development.closure ];
            env = {
              IDLEFORGE_DEPENDENCY_CLOSURE = "${development.closure}";
              WORKTRUNK_WORKTREE_PATH = "~/projects/worktrees/{{ repo }}/wt-{{ branch | sanitize }}";
            };
          };
        }
      );

      checks = forAllSystems (
        system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
          development = developmentTools system;
        in
        (import ./nix/checks {
          inherit pkgs;
          repositoryQuality = self.packages.${system}.repository-quality;
          dependencyClosure = development.closure;
          source = self;
        })
        // lib.optionalAttrs (self.packages.${system} ? devspace) {
          devspace = self.packages.${system}.devspace.tests.runtime;
          lan-mouse = self.packages.${system}.lan-mouse.tests.runtime;
        }
      );
    };
}
