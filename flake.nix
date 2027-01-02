{
  description = "Nix Packages repository environment";

  inputs = {
    nixpkgs.url = "https://flakehub.com/f/DeterminateSystems/nixpkgs-weekly/=0.1.1143916";
    anki-connect-server = {
      url = "github:glechic/anki-connect-server/0fd8f7ece19a617421583b1fbc871f4871257e0a";
      flake = false;
    };

    pyproject-nix = {
      url = "github:pyproject-nix/pyproject.nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    uv2nix = {
      url = "github:pyproject-nix/uv2nix";
      inputs = {
        pyproject-nix.follows = "pyproject-nix";
        nixpkgs.follows = "nixpkgs";
      };
    };
    pyproject-build-systems = {
      url = "github:pyproject-nix/build-system-pkgs";
      inputs = {
        pyproject-nix.follows = "pyproject-nix";
        uv2nix.follows = "uv2nix";
        nixpkgs.follows = "nixpkgs";
      };
    };
  };

  outputs =
    inputs@{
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
            config.allowUnfreePredicate = pkg: lib.getName pkg == "anki-connect-server";
          };

        in
        import ./nix/packages {
          inherit lib pkgs inputs;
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
          anki-connect-server = self.packages.${system}.anki-connect-server;
          devspace = self.packages.${system}.devspace.tests.runtime;
          lan-mouse = self.packages.${system}.lan-mouse.tests.runtime;
        }
      );
    };
}
