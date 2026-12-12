{
  autoPatchelfHook,
  bash,
  buildNpmPackage,
  fetchurl,
  git,
  lib,
  makeWrapper,
  ncurses,
  node-gyp,
  nodejs_24,
  python3,
  runCommand,
  stdenv,
}:

let
  version = "1.0.8";
  buildNpmPackageForDevSpace = buildNpmPackage.override { nodejs = nodejs_24; };
  sourceHash = "sha256-WVePcYVcFggmaC+gQJyohSh/7nn1SbVxKNiWI0j/ZIg=";
  packageLockHash = "sha256-Ouk+7hSIJFUZ/GheFttsgsBy0kheZvxYJrVPZZaygcA=";
  upstreamPackageLock = fetchurl {
    url = "https://raw.githubusercontent.com/Waishnav/devspace/v${version}/package-lock.json";
    hash = packageLockHash;
  };
  packageLock =
    runCommand "devspace-${version}-package-lock.json" { nativeBuildInputs = [ python3 ]; }
      ''
        ${python3}/bin/python - ${upstreamPackageLock} "$out" <<'PY'
        import json
        import sys

        source, destination = sys.argv[1:]
        lock = json.load(open(source))
        # Upstream's v1.0.8 lock omits integrity for these three published nested packages.
        integrities = {
            "node_modules/@earendil-works/pi-coding-agent/node_modules/@earendil-works/pi-agent-core": "sha512-3qw0/GeRQBU/nlGjDe5Yb7ePKTmoxefx2YxyKMFAviFUMXpFexBG/hS7mBtwFahFvzrrTPPoRT6sFIDjwoDWPQ==",
            "node_modules/@earendil-works/pi-coding-agent/node_modules/@earendil-works/pi-ai": "sha512-jPZLMeGL5kkMSEAwAklfXTMHqZvfhsJtCCpKGIr5Duk7mc0n4skjB1dugk7y0z3z8ZHIUCmPAWHdyDqgUz5vdA==",
            "node_modules/@earendil-works/pi-coding-agent/node_modules/@earendil-works/pi-tui": "sha512-2BJI6qwRQfnM0Q7seL1+SbacU/jRRjBnN7Hu3n9BjAn7/s5FaBNnvdD1qBQYRsFTHfjqMaDsjYqanPyqwXj99w==",
        }
        for path, integrity in integrities.items():
            lock["packages"][path]["integrity"] = integrity
        with open(destination, "w") as output:
            json.dump(lock, output, indent=2)
            output.write("\n")
        PY
      '';
  check = import ./devspace/check.nix { inherit bash nodejs_24 version; };
  package = buildNpmPackageForDevSpace {
    pname = "devspace";
    inherit version;

    src = fetchurl {
      url = "https://registry.npmjs.org/@waishnav/devspace/-/devspace-${version}.tgz";
      hash = sourceHash;
    };
    sourceRoot = "package";
    npmDepsHash = "sha256-YyjrMYUVpBrMc4mt27aebvxAfmhHWieFWMoxnT4P2uo=";
    dontNpmBuild = true;
    makeCacheWritable = true;
    npmInstallFlags = [ "--omit=dev" ];
    patches = [
      ./devspace/openai-session-env.patch
      ./devspace/session-activity.patch
    ];

    postPatch = ''
      cp ${packageLock} package-lock.json
      cp ${./devspace/activity.mjs} dist/activity.mjs
      cp ${./devspace/activity-cli.mjs} dist/activity-cli.mjs
      cp ${./devspace/activity.test.mjs} dist/activity.test.mjs
    '';

    nativeBuildInputs = [
      autoPatchelfHook
      makeWrapper
      node-gyp
      nodejs_24
      python3
    ];
    buildInputs = [
      ncurses
      stdenv.cc.cc.lib
    ];
    npm_config_nodedir = nodejs_24;
    autoPatchelfIgnoreMissingDeps = [ "libc.musl-x86_64.so.1" ];

    postInstall = ''
      makeWrapper ${nodejs_24}/bin/node "$out/bin/devspace-activity" \
        --add-flags "$out/lib/node_modules/@waishnav/devspace/dist/activity-cli.mjs"
      wrapProgram "$out/bin/devspace" \
        --prefix PATH : ${lib.makeBinPath [ bash ]} \
        --suffix PATH : ${lib.makeBinPath [ git ]}
    '';

    doInstallCheck = true;
    installCheckPhase = ''
      runHook preInstallCheck
      package="$out"
      ${check}
      runHook postInstallCheck
    '';

    passthru.tests.runtime =
      runCommand "devspace-runtime-check"
        {
          nativeBuildInputs = [
            bash
            git
            nodejs_24
          ];
        }
        ''
          package=${package}
          ${check}
          touch "$out"
        '';

    passthru.fleetProvenance = {
      source = "npm";
      package = "@waishnav/devspace";
      inherit version sourceHash packageLockHash;
      revision = "npm:${version}";
      npmIntegrity = "sha512-uyEgFUmt8UcxRy7xnH2rddYdEm6lLIPMKgS2JHwRP7qVnWFtC7j1l4//EOfEVhO4NqGMckWxixNkCWAHPvgZqg==";
    };

    meta = {
      description = "Secure local coding workspace exposed through an MCP server";
      homepage = "https://github.com/Waishnav/devspace";
      license = lib.licenses.mit;
      mainProgram = "devspace";
      platforms = [ "x86_64-linux" ];
    };
  };
in
package
