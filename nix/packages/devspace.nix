{
  autoPatchelfHook,
  bash,
  fetchFromGitHub,
  fetchPnpmDeps,
  fetchurl,
  git,
  lib,
  makeWrapper,
  ncurses,
  nodejs_24,
  nodejs-slim_24,
  pnpm_11,
  pnpmConfigHook,
  runCommand,
  stdenv,
}:

let
  pnpm = pnpm_11.override { nodejs-slim = nodejs-slim_24; };
  configurePnpm = offline: ''
    printf '\nignoredOptionalDependencies:\n  - "@anthropic-ai/claude-agent-sdk-*"\n' >> pnpm-workspace.yaml
    pnpm install ${lib.optionalString offline "--offline"} --lockfile-only --no-frozen-lockfile --ignore-scripts
  '';
  package = stdenv.mkDerivation (finalAttrs: {
    pname = "devspace";
    version = "1.1.1";

    src = fetchFromGitHub {
      owner = "Waishnav";
      repo = "devspace";
      tag = "v${finalAttrs.version}";
      hash = "sha256-aKsUaYuPiaH3r0CxPnBzDqeQ9MB37mO4qEmObX79qO4=";
    };

    pnpmDeps = fetchPnpmDeps {
      inherit (finalAttrs)
        pname
        version
        src
        pnpmInstallFlags
        ;
      inherit pnpm;
      prePnpmInstall = configurePnpm false;
      fetcherVersion = 5;
      hash = "sha256-2tMOB3sTeZCc5A4W3b7H9LW6EVBEMc4IyRA/fym2fg8=";
    };

    pnpmInstallFlags = [ "--prod" ];
    prePnpmInstall = configurePnpm true;

    nativeBuildInputs = [
      autoPatchelfHook
      makeWrapper
      nodejs_24
      pnpm
      pnpmConfigHook
    ];
    buildInputs = [
      ncurses
      stdenv.cc.cc.lib
    ];
    autoPatchelfIgnoreMissingDeps = [ "libc.musl-x86_64.so.1" ];

    dontBuild = true;
    installPhase = ''
      runHook preInstall
      package="$out/lib/node_modules/@waishnav/devspace"
      mkdir -p "$package"
      tar -xzf ${finalAttrs.passthru.releaseTarball} --strip-components=1 -C "$package"
      mv node_modules "$package/"
      node --input-type=module - "$package" <<'NODE'
      import assert from "node:assert/strict";
      import { readFileSync } from "node:fs";
      const read = path => JSON.parse(readFileSync(path, "utf8"));
      const source = read("package.json");
      const release = read(process.argv[2] + "/package.json");
      assert.equal(release.version, "${finalAttrs.version}");
      for (const field of ["dependencies", "optionalDependencies", "packageManager", "engines"]) {
        assert.deepEqual(release[field], source[field], field);
      }
      NODE
      for executable in devspace devspace-agentd; do
        makeWrapper ${nodejs_24}/bin/node "$out/bin/$executable" \
          --add-flags "$package/bin/$executable.js" \
          --prefix PATH : ${lib.makeBinPath [ bash ]} \
          --suffix PATH : ${lib.makeBinPath [ git ]}
      done
      runHook postInstall
    '';

    passthru = {
      releaseTarball = fetchurl {
        url = "https://registry.npmjs.org/@waishnav/devspace/-/devspace-${finalAttrs.version}.tgz";
        hash = "sha256-DmddqNe+prv6NENPUwrt8AugtO+LsuVmvYSvHSCVg5w=";
      };
      tests.runtime =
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
            ${import ./devspace/check.nix {
              inherit bash nodejs_24;
              inherit (finalAttrs) version;
            }}
            touch "$out"
          '';
    };

    meta = {
      description = "Secure local coding workspace exposed through an MCP server";
      homepage = "https://github.com/Waishnav/devspace";
      license = lib.licenses.mit;
      mainProgram = "devspace";
      platforms = [ "x86_64-linux" ];
    };
  });
in
package
