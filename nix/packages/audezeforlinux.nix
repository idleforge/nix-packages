{
  lib,
  stdenvNoCC,
  fetchzip,
  python3,
}:
let
  rev = "d02d6f03f2be36845b7e1bbc0fe86c43e4cdd4c6";
in
stdenvNoCC.mkDerivation {
  pname = "audezeforlinux";
  version = "0.1.0-unstable-${builtins.substring 0 7 rev}";

  src = fetchzip {
    url = "https://codeload.github.com/scotthowson/audezeforlinux/tar.gz/${rev}";
    extension = "tar.gz";
    hash = "sha256-YbdeWeyye2gExXh/1IW6ADI8ZeeoNC2nOoNQ1l7HBbs=";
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
    homepage = "https://github.com/scotthowson/audezeforlinux";
    license = lib.licenses.mit;
    mainProgram = "audezeforlinux";
    platforms = lib.platforms.linux;
  };
}
