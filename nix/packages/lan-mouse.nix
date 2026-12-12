{ pkgs }:
let
  upstream = pkgs.lan-mouse;
  patchedSource = pkgs.applyPatches {
    name = "lan-mouse-${upstream.version}-evdev-source";
    inherit (upstream) src;
    patches = [ ./lan-mouse/evdev-emulation.patch ];
  };
  package = pkgs.rustPlatform.buildRustPackage {
    pname = "lan-mouse";
    inherit (upstream) version;
    src = patchedSource;
    cargoHash = "sha256-SqsveuXJK3Hb0WQDI9m8yz4vThjnYz5bwWTK8bay3hc=";
    nativeBuildInputs = [ pkgs.pkg-config ];
    buildInputs = [ pkgs.libgit2 ];
    cargoBuildFlags = [
      "--bin"
      "lan-mouse"
      "--no-default-features"
      "--features"
      "layer_shell_capture,evdev_emulation"
    ];
    doCheck = false;
    postInstall = ''
      install -Dm644 LICENSE "$out/share/licenses/lan-mouse/LICENSE"
    '';
    passthru.tests.runtime =
      pkgs.runCommand "lan-mouse-runtime-check" { nativeBuildInputs = [ pkgs.python3 ]; }
        ''
          test -f ${package}/share/licenses/lan-mouse/LICENSE
          python ${./lan-mouse/check.py} ${package}/bin/lan-mouse --features-only
          touch "$out"
        '';
    meta = upstream.meta // {
      description = "Daemon-only Lan Mouse with raw evdev emulation (upstream PR #465 backport)";
    };
  };
in
package
