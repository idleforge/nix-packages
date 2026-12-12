{
  bash,
  nodejs_24,
  version,
}:
''
  ${nodejs_24}/bin/node --test "$package/lib/node_modules/@waishnav/devspace/dist/activity.test.mjs"
  test "$($package/bin/devspace --version)" = "${version}"
  HOME="$TMPDIR/doctor-home" $package/bin/devspace doctor 2>&1 | tee doctor.log
  grep -F "Git: git version" doctor.log
  mkdir -p "$TMPDIR/caller-git/bin"
  cat > "$TMPDIR/caller-git/bin/git" <<'SH'
  #!${bash}/bin/bash
  printf 'git version caller-path-precedence\n'
  SH
  chmod +x "$TMPDIR/caller-git/bin/git"
  HOME="$TMPDIR/doctor-home" PATH="$TMPDIR/caller-git/bin:$PATH" \
    $package/bin/devspace doctor 2>&1 | tee caller-path-doctor.log
  grep -F "Git: git version caller-path-precedence" caller-path-doctor.log
  grep -F "SQLite native dependency: ok" doctor.log
  test "$(${nodejs_24}/bin/node -e "console.log(require('$package/lib/node_modules/@waishnav/devspace/node_modules/better-sqlite3/package.json').version)")" = "12.10.0"
  (
    cd "$package/lib/node_modules/@waishnav/devspace"
    ${nodejs_24}/bin/node --input-type=module <<'NODE'
  import * as pty from "node-pty";

  let output = "";
  await new Promise((resolve, reject) => {
    const child = pty.spawn("${bash}/bin/bash", ["-lc", "printf devspace-pty-ok"], {
      name: "xterm-256color",
      cols: 80,
      rows: 24,
      cwd: process.cwd(),
      env: process.env,
    });
    child.onData((data) => { output += data; });
    child.onExit(({ exitCode }) => {
      if (exitCode !== 0 || !output.includes("devspace-pty-ok")) {
        reject(new Error("node-pty smoke failed: exit=" + exitCode + " output=" + JSON.stringify(output)));
        return;
      }
      resolve();
    });
  });
  console.log("PTY native dependency: ok");
  NODE
  ) | tee pty.log
  grep -F "PTY native dependency: ok" pty.log

  contract_root="$TMPDIR/devspace-contract-workspace"
  contract_shell="$TMPDIR/devspace-contract-shell/bin/bash"
  mkdir -p "$contract_root" "$(dirname "$contract_shell")"
  cat > "$contract_shell" <<'SH'
  #!${bash}/bin/bash
  printf 'devspace-shell-contract:%s:%s:%s\n' \
    "''${DEVSPACE_WORKSPACE_ROOT:-}" \
    "''${DEVSPACE_WORKSPACE_ID:-}" \
    "''${AGENT_RUNTIME_SESSION_ID:-}"
  exec ${bash}/bin/bash "$@"
  SH
  chmod +x "$contract_shell"
  (
    cd "$package/lib/node_modules/@waishnav/devspace"
    DEVSPACE_CONTRACT_SHELL="$contract_shell" \
    DEVSPACE_CONTRACT_WORKSPACE="$contract_root" \
    ${nodejs_24}/bin/node --input-type=module <<'NODE'
  import { ProcessSessionManager } from "./dist/process-sessions.js";
  import { ActivityRegistry } from "./dist/activity.mjs";

  const shell = process.env.DEVSPACE_CONTRACT_SHELL;
  const workspaceRoot = process.env.DEVSPACE_CONTRACT_WORKSPACE;
  if (!shell || !workspaceRoot) throw new Error("missing DevSpace contract fixture paths");

  process.env.SHELL = shell;
  const activity = new ActivityRegistry();
  const manager = new ProcessSessionManager({ activity });
  try {
    const snapshot = await manager.start({
      workspaceId: "contract-workspace",
      command: "printf command-ok",
      cwd: workspaceRoot,
      workspaceRoot,
      agentRuntimeSessionId: "contract-conversation-pipe",
      yieldTimeMs: 5_000,
    });
    const marker = "devspace-shell-contract:" + workspaceRoot + ":contract-workspace:contract-conversation-pipe";
    if (snapshot.exitCode !== 0 || !snapshot.output.includes(marker) || !snapshot.output.includes("command-ok")) {
      throw new Error(
        "DevSpace shell/workspace contract failed: " + JSON.stringify(snapshot),
      );
    }
    const ptySnapshot = await manager.start({
      workspaceId: "contract-workspace-pty",
      command: "printf pty-command-ok",
      cwd: workspaceRoot,
      workspaceRoot,
      agentRuntimeSessionId: "contract-conversation-pty",
      tty: true,
      yieldTimeMs: 5_000,
    });
    const ptyMarker = "devspace-shell-contract:" + workspaceRoot + ":contract-workspace-pty:contract-conversation-pty";
    if (ptySnapshot.exitCode !== 0 || !ptySnapshot.output.includes(ptyMarker) || !ptySnapshot.output.includes("pty-command-ok")) {
      throw new Error(
        "DevSpace PTY session contract failed: " + JSON.stringify(ptySnapshot),
      );
    }
    for (const id of ["contract-conversation-pipe", "contract-conversation-pty"]) {
      const status = activity.snapshot(id);
      if (status.status !== "observed" || status.runningProcesses.length !== 0 || status.lastActivity.event !== "process_exit") {
        throw new Error("Process lifecycle diagnostic failed: " + JSON.stringify(status));
      }
    }
  } finally {
    manager.shutdown();
  }
  console.log("DevSpace shell workspace contract: ok");
  NODE
  ) | tee shell-contract.log
  grep -F "DevSpace shell workspace contract: ok" shell-contract.log

  lifecycle_root="$TMPDIR/devspace-http-lifecycle"
  lifecycle_workspace="$lifecycle_root/workspace"
  lifecycle_workspace_two="$lifecycle_workspace/secondary"
  mkdir -p "$lifecycle_workspace_two"
  (
    cd "$package/lib/node_modules/@waishnav/devspace"
    DEVSPACE_EXECUTABLE="$package/bin/devspace" \
    TEST_ROOT="$lifecycle_root" \
    TEST_WORKSPACE="$lifecycle_workspace" \
    TEST_WORKSPACE_TWO="$lifecycle_workspace_two" \
    ${nodejs_24}/bin/node --input-type=module <<'NODE'
  import { createHash } from "node:crypto";
  import { spawn, spawnSync } from "node:child_process";
  import { createServer as createNetServer } from "node:net";
  import { Client } from "@modelcontextprotocol/sdk/client/index.js";
  import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
  import { resourceUrlFromServerUrl } from "@modelcontextprotocol/sdk/shared/auth-utils.js";
  import { loadConfig } from "./dist/config.js";
  import { SqliteOAuthStore } from "./dist/oauth-store.js";
  import { queryActivity } from "./dist/activity.mjs";

  const reservation = createNetServer();
  await new Promise((resolve, reject) => reservation.listen(0, "127.0.0.1", resolve).once("error", reject));
  const address = reservation.address();
  if (!address || typeof address === "string") throw new Error("failed to reserve a test port");
  const port = address.port;
  await new Promise((resolve, reject) => reservation.close((error) => error ? reject(error) : resolve()));

  const root = process.env.TEST_ROOT;
  const workspace = process.env.TEST_WORKSPACE;
  const workspaceTwo = process.env.TEST_WORKSPACE_TWO;
  const executable = process.env.DEVSPACE_EXECUTABLE;
  if (!root || !workspace || !workspaceTwo || !executable) throw new Error("missing lifecycle fixture paths");
  const environment = {
    ...process.env,
    HOME: root,
    HOST: "127.0.0.1",
    PORT: String(port),
    DEVSPACE_CONFIG_DIR: root + "/config",
    DEVSPACE_STATE_DIR: root + "/state",
    DEVSPACE_ALLOWED_ROOTS: workspace,
    DEVSPACE_PUBLIC_BASE_URL: "http://127.0.0.1:" + port,
    DEVSPACE_OAUTH_OWNER_TOKEN: "test-owner-token-long-enough",
    DEVSPACE_SUBAGENTS: "false",
    DEVSPACE_TOOL_MODE: "codex",
  };
  delete environment.AGENT_RUNTIME_SESSION_ID;
  const config = loadConfig(environment);
  const mcpUrl = new URL("/mcp", config.publicBaseUrl);
  const resource = resourceUrlFromServerUrl(mcpUrl);
  const token = "test-access-token";
  const store = new SqliteOAuthStore(config.stateDir);
  const registered = store.registerClient({
    client_name: "devspace-lifecycle-test",
    redirect_uris: ["http://127.0.0.1/callback"],
  }, ["127.0.0.1"]);
  store.saveAccessToken(createHash("sha256").update(token).digest("base64url"), {
    clientId: registered.client_id,
    scopes: config.oauth.scopes,
    expiresAt: Math.floor(Date.now() / 1000) + 300,
    resource: resource.href,
  });
  store.close();

  const child = spawn(executable, ["serve"], { env: environment, stdio: ["ignore", "pipe", "pipe"] });
  let output = "";
  child.stdout.on("data", (chunk) => { output += chunk; });
  child.stderr.on("data", (chunk) => { output += chunk; });
  const exited = new Promise((resolve) => child.once("exit", (code, signal) => resolve({ code, signal })));
  for (let attempt = 0; attempt < 100; attempt += 1) {
    if (child.exitCode !== null) throw new Error("DevSpace exited during startup: " + output);
    try {
      const response = await fetch(new URL("/healthz", config.publicBaseUrl));
      if (response.ok) break;
    } catch {}
    if (attempt === 99) throw new Error("DevSpace did not become healthy: " + output);
    await new Promise((resolve) => setTimeout(resolve, 50));
  }

  const connectClient = async (name) => {
    const client = new Client({ name, version: "1.0.0" });
    const transport = new StreamableHTTPClientTransport(mcpUrl, {
      requestInit: { headers: { Authorization: "Bearer " + token } },
    });
    await client.connect(transport);
    return client;
  };
  const sessionMeta = (sessionId) => ({ "openai/session": sessionId });
  const openWorkspace = async (client, path, sessionId) => {
    const opened = await client.callTool({
      name: "open_workspace",
      arguments: { path },
      _meta: sessionMeta(sessionId),
    });
    if (opened.isError) throw new Error("open_workspace returned an error");
    const workspaceId = opened.structuredContent?.workspaceId;
    if (typeof workspaceId !== "string") throw new Error("open_workspace omitted workspaceId");
    return workspaceId;
  };
  const commandIdentity = async (client, workspaceId, sessionId) => {
    const request = {
      name: "exec_command",
      arguments: {
        workspaceId,
        cmd: "printf '%s|%s|%s' \"''${AGENT_RUNTIME_SESSION_ID-unset}\" \"''${DEVSPACE_WORKSPACE_ID-unset}\" \"''${DEVSPACE_WORKSPACE_ROOT-unset}\"",
      },
    };
    if (sessionId !== undefined) request._meta = sessionMeta(sessionId);
    const result = await client.callTool(request);
    if (result.isError) throw new Error("exec_command returned an error");
    const output = result.structuredContent?.result;
    if (typeof output !== "string") throw new Error("exec_command omitted result output");
    return output.split("\n", 1)[0];
  };
  let client = await connectClient("devspace-lifecycle-test");
  try {
    const workspaceA = await openWorkspace(client, workspace, "conversation-a");
    const workspaceB = await openWorkspace(client, workspace, "conversation-b");
    if (workspaceA === workspaceB) throw new Error("two conversations shared one workspace identity");
    const workspaceA2 = await openWorkspace(client, workspaceTwo, "conversation-a");
    if (workspaceA === workspaceA2) throw new Error("distinct work locations reused one workspace identity");

    const identityA = await commandIdentity(client, workspaceA, "conversation-a");
    const identityB = await commandIdentity(client, workspaceB, "conversation-b");
    const identityA2 = await commandIdentity(client, workspaceA2, "conversation-a");
    if (identityA !== `conversation-a|''${workspaceA}|''${workspace}`) throw new Error("conversation A command identity mismatch: " + identityA);
    if (identityB !== `conversation-b|''${workspaceB}|''${workspace}`) throw new Error("conversation B command identity mismatch: " + identityB);
    if (identityA2 !== `conversation-a|''${workspaceA2}|''${workspaceTwo}`) throw new Error("cross-workspace conversation identity mismatch: " + identityA2);
    const statusA = await queryActivity(config.stateDir, "conversation-a");
    const statusB = await queryActivity(config.stateDir, "conversation-b");
    if (statusA.status !== "observed" || statusB.status !== "observed" || statusA.outstandingCalls.length || statusA.runningProcesses.length) {
      throw new Error("Exact-conversation diagnostic failed: " + JSON.stringify({ statusA, statusB }));
    }
    const diagnosticEnvironment = { ...environment };
    delete diagnosticEnvironment.DEVSPACE_OAUTH_OWNER_TOKEN;
    const inspected = spawnSync(executable.replace(/\/devspace$/, "/devspace-activity"), ["conversation-a"], {
      env: diagnosticEnvironment, encoding: "utf8", timeout: 5000,
    });
    if (inspected.status !== 0 || JSON.parse(inspected.stdout).status !== "observed") {
      throw new Error("Read-only CLI required OAuth credentials or failed: " + inspected.stderr);
    }
    const yielded = await client.callTool({
      name: "exec_command",
      arguments: { workspaceId: workspaceA, cmd: "printf retained-output; sleep 60", yieldTimeMs: 0 },
      _meta: sessionMeta("conversation-a"),
    });
    const processSessionId = yielded.structuredContent?.sessionId;
    if (typeof processSessionId !== "number") throw new Error("fixture process did not yield");
    const running = await queryActivity(config.stateDir, "conversation-a");
    if (running.runningProcesses[0]?.processSessionId !== processSessionId || running.outstandingCalls.length !== 0) {
      throw new Error("Yielded process was mistaken for completed execution");
    }
    if ((await queryActivity(config.stateDir, "conversation-b")).runningProcesses.length !== 0) {
      throw new Error("Unrelated conversation received process activity");
    }
    const missingIdentity = await commandIdentity(client, workspaceA, undefined);
    if (missingIdentity !== `unset|''${workspaceA}|''${workspace}`) throw new Error("missing conversation metadata inherited an identity: " + missingIdentity);
    if ((await queryActivity(config.stateDir, "conversation-a")).status !== "incomplete") {
      throw new Error("Missing identity did not mark the observation gap");
    }

    const tools = await client.listTools();
    if (!tools.tools.some((tool) => tool.name === "open_workspace")) throw new Error("second MCP operation failed");
    if (child.exitCode !== null) throw new Error("DevSpace exited after MCP operations: " + output);

    await client.close();
    client = await connectClient("devspace-lifecycle-reconnect-test");
    const reconnectedWorkspaceA = await openWorkspace(client, workspace, "conversation-a");
    if (reconnectedWorkspaceA !== workspaceA) throw new Error("conversation workspace was not reused after MCP reconnect");
    const reconnectedIdentity = await commandIdentity(client, reconnectedWorkspaceA, "conversation-a");
    if (reconnectedIdentity !== `conversation-a|''${workspaceA}|''${workspace}`) throw new Error("conversation identity changed after MCP reconnect: " + reconnectedIdentity);
    if ((await queryActivity(config.stateDir, "conversation-a")).runningProcesses[0]?.processSessionId !== processSessionId) {
      throw new Error("MCP disconnect lost outstanding process evidence");
    }
    const polled = await client.callTool({
      name: "write_stdin", arguments: { workspaceId: workspaceA, sessionId: processSessionId, yieldTimeMs: 0 },
      _meta: sessionMeta("conversation-a"),
    });
    const combined = yielded.structuredContent.result + polled.structuredContent.result;
    if (!combined.includes("retained-output")) throw new Error("Diagnostic consumed process output");
    await client.callTool({
      name: "write_stdin", arguments: { workspaceId: workspaceA, sessionId: processSessionId, chars: "\u0003", yieldTimeMs: 5000 },
      _meta: sessionMeta("conversation-a"),
    });
    if ((await queryActivity(config.stateDir, "conversation-a")).runningProcesses.length !== 0) {
      throw new Error("Process exit was not observed");
    }
    const events = output.split("\n").flatMap(line => { try { return [JSON.parse(line)]; } catch { return []; } });
    for (const event of ["tool_call", "tool_call_start", "tool_call_result", "process_start", "process_exit"]) {
      if (!events.some(entry => entry.event === event && entry.sessionId === "conversation-a")) {
        throw new Error("Missing exact-conversation log event: " + event);
      }
    }
  } finally {
    await client.close().catch(() => undefined);
    child.kill("SIGTERM");
  }
  const result = await exited;
  if (result.code !== 0 || result.signal !== null || /Assertion failed|RemoveEnvironmentCleanupHook/.test(output)) {
    throw new Error("DevSpace did not shut down cleanly: " + JSON.stringify(result) + "\n" + output);
  }
  console.log("DevSpace HTTP MCP lifecycle: ok");
  NODE
  ) | tee http-lifecycle.log
  grep -F "DevSpace HTTP MCP lifecycle: ok" http-lifecycle.log
''
