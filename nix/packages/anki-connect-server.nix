{
  inputs,
  lib,
  python313,
  callPackage,
  runCommand,
}:

let
  src = inputs.anki-connect-server.outPath;
  inherit (builtins.fromTOML (builtins.readFile (src + "/pyproject.toml"))) project;
  hasLicense =
    project ? license
    || project ? license-files
    || lib.any (lib.hasPrefix "License ::") (project.classifiers or [ ])
    || lib.any (name: builtins.match "(licen[cs]e|copying|copyright).*" (lib.toLower name) != null) (
      builtins.attrNames (builtins.readDir src)
    );
  workspace = inputs.uv2nix.lib.workspace.loadWorkspace { workspaceRoot = src; };
  packages = (callPackage inputs.pyproject-nix.build.packages { python = python313; }).overrideScope (
    lib.composeManyExtensions [
      inputs.pyproject-build-systems.overlays.default
      (workspace.mkPyprojectOverlay { sourcePreference = "wheel"; })
      (final: prev: {
        anki-connect-server = prev.anki-connect-server.overrideAttrs (old: {
          nativeBuildInputs =
            (old.nativeBuildInputs or [ ]) ++ final.resolveBuildSystem { setuptools = [ ]; };
        });
      })
    ]
  );
  env = packages.mkVirtualEnv "anki-connect-runtime" workspace.deps.default;
in
assert lib.assertMsg (!hasLicense) "Review the new upstream Anki Connect license before publishing";
runCommand "anki-connect-server-${project.version}"
  {
    meta = {
      inherit (project) description;
      homepage = "https://github.com/glechic/anki-connect-server";
      mainProgram = project.name;
    };
  }
  ''
    mkdir -p "$out/bin"
    ln -s ${env}/bin/anki-connect-server "$out/bin/"
    export HOME="$TMPDIR"
    ${env}/bin/python - "$out/bin/anki-connect-server" <<'PY'
    import asyncio
    import sys
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def check():
        server = StdioServerParameters(command=sys.argv[1], args=["mcp"])
        async with stdio_client(server) as streams, ClientSession(*streams) as client:
            await client.initialize()
            tools = await client.list_tools()
            assert {"sync", "add_note", "find_notes"} <= {tool.name for tool in tools.tools}

    asyncio.run(asyncio.wait_for(check(), timeout=30))
    PY
  ''
