{
  lib,
  stdenvNoCC,
  fetchzip,
  python3,
}:
let
  rev = "e158a4e8ea85eeb07d0f3acd55885340eb81c80e";
in
stdenvNoCC.mkDerivation {
  pname = "audezeforlinux";
  version = "0.1.0-unstable-${builtins.substring 0 7 rev}";

  src = fetchzip {
    url = "https://codeload.github.com/junaydirfan/audezeforlinux/tar.gz/${rev}";
    extension = "tar.gz";
    hash = "sha256-57z+9V4w/biW6vgH7BSyeu0pJjEfoeTiRlRZBdkVKVc=";
  };

  buildInputs = [ python3 ];

  installPhase = ''
    install -Dm755 maxwell_ctl.py "$out/lib/audezeforlinux/maxwell_ctl.py"
    cp -r maxwell2 "$out/lib/audezeforlinux/"
    mkdir -p "$out/bin"
    ln -s "$out/lib/audezeforlinux/maxwell_ctl.py" "$out/bin/audezeforlinux"
    install -Dm644 udev/*.rules -t "$out/lib/udev/rules.d"
    install -Dm644 LICENSE -t "$out/share/licenses/audezeforlinux"
  '';

  doInstallCheck = true;
  installCheckPhase = ''
    cd "$TMPDIR"
    export PYTHONDONTWRITEBYTECODE=1
    "$out/bin/audezeforlinux" dashboard --help
    PYTHONPATH="$out/lib/audezeforlinux" ${python3}/bin/python3 -c 'import curses, maxwell2.interactive'
  '';

  meta = {
    description = "CLI and interactive dashboard for Audeze Maxwell headsets";
    homepage = "https://github.com/junaydirfan/audezeforlinux";
    license = lib.licenses.mit;
    mainProgram = "audezeforlinux";
    platforms = lib.platforms.linux;
  };
}
