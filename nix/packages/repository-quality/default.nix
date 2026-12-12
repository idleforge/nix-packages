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
    install -Dm644 ${./repository_structure.py} "$out/libexec/repository_structure.py"
    install -Dm644 ${./repository_environment.py} "$out/libexec/repository_environment.py"
    install -Dm644 ${./repository-dependency-inventory-v1.schema.json} \
      "$out/share/repository-environment/repository-dependency-inventory-v1.schema.json"

    makeWrapper ${python3}/bin/python3 "$out/bin/markdown-prose" \
      --add-flags "$out/libexec/markdown_prose.py"
    makeWrapper ${python3}/bin/python3 "$out/bin/repository-structure" \
      --add-flags "$out/libexec/repository_structure.py" \
      --prefix PATH : ${lib.makeBinPath [ git ]}
    makeWrapper ${python3}/bin/python3 "$out/bin/repository-environment" \
      --add-flags "$out/libexec/repository_environment.py"
  ''
