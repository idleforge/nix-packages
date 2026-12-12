{
  bash,
  nodejs_24,
  version,
}:
''
  test "$("$package/bin/devspace" --version)" = "${version}"
  test -x "$package/bin/devspace-agentd"
  test -f "$package/lib/node_modules/@waishnav/devspace/LICENSE"
  test -z "$(find "$package" -name 'claude-agent-sdk-*' -print -quit)"
  export HOME="$TMPDIR/devspace-home"
  mkdir -p "$HOME"
  "$package/bin/devspace" doctor | tee doctor.log
  grep -F "Git: git version" doctor.log
  grep -F "SQLite: ok (node:sqlite" doctor.log
  mkdir -p "$TMPDIR/caller-git/bin"
  cat > "$TMPDIR/caller-git/bin/git" <<'SH'
  #!${bash}/bin/bash
  printf 'git version caller-path-precedence\n'
  SH
  chmod +x "$TMPDIR/caller-git/bin/git"
  PATH="$TMPDIR/caller-git/bin:$PATH" "$package/bin/devspace" doctor | tee caller-path-doctor.log
  grep -F "Git: git version caller-path-precedence" caller-path-doctor.log
  export DEVSPACE_TEST_EXECUTABLE="$package/bin/devspace"
  export DEVSPACE_TEST_SHELL="${bash}/bin/bash"
  cd "$package/lib/node_modules/@waishnav/devspace"
  ${nodejs_24}/bin/node --input-type=module < ${./check.mjs}
''
