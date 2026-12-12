{
  git,
  lib,
  makeWrapper,
  python3,
  runCommand,
}:

runCommand "repository-quality-1.0.0"
  {
    nativeBuildInputs = [ makeWrapper ];
    meta.license = lib.licenses.mit;
  }
  ''
    install -Dm644 ${../../../LICENSE} "$out/share/licenses/repository-quality/LICENSE"
    install -Dm644 ${./markdown_prose.py} "$out/libexec/markdown_prose.py"

    makeWrapper ${python3}/bin/python3 "$out/bin/markdown-prose" \
      --add-flags "$out/libexec/markdown_prose.py" \
      --prefix PATH : ${lib.makeBinPath [ git ]}
  ''
