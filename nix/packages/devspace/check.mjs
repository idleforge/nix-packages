import assert from "node:assert/strict";
import { spawn, execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { once } from "node:events";
import { mkdir, mkdtemp, writeFile } from "node:fs/promises";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import { loadConfig } from "./dist/config.js";
import { SqliteOAuthStore } from "./dist/oauth-store.js";
import { WorkspaceActivityStore } from "./dist/workspace-activity-store.js";

const root = await mkdtemp(join(tmpdir(), "devspace-check-"));
const configDir = join(root, "config");
const workspace = join(root, "workspace");
const stateDir = join(root, "state");
await mkdir(configDir);
await mkdir(workspace);
await mkdir(join(workspace, "secondary"));
execFileSync("git", ["init", "-q", workspace]);

const reservation = createServer();
reservation.listen(0, "127.0.0.1");
await once(reservation, "listening");
const port = reservation.address().port;
await new Promise((resolve, reject) => reservation.close(error => error ? reject(error) : resolve()));
const publicBaseUrl = "http://127.0.0.1:" + port;
const env = {
  ...process.env,
  HOME: root,
  SHELL: process.env.DEVSPACE_TEST_SHELL,
  DEVSPACE_CONFIG_DIR: configDir,
  DEVSPACE_OAUTH_OWNER_TOKEN: "package-test-owner-token",
};
delete env.AGENT_RUNTIME_SESSION_ID;
await writeFile(join(configDir, "config.jsonc"), JSON.stringify({
  configVersion: 1,
  server: { host: "127.0.0.1", port, publicBaseUrl },
  workspaces: { allowedRoots: [workspace], worktreeRoot: join(root, "worktrees") },
  storage: { stateDir },
  tools: { mode: "codex" },
  subagents: { enabled: false, providers: [] },
  logging: { level: "silent" },
}));

const config = loadConfig(env);
const url = new URL("/mcp", config.publicBaseUrl);
const token = "package-test-access-token";
const store = new SqliteOAuthStore(stateDir);
const registration = store.registerClient({
  redirect_uris: ["http://127.0.0.1/callback"],
}, config.oauth.allowedRedirectHosts);
store.saveAccessToken(createHash("sha256").update(token).digest("base64url"), {
  clientId: registration.client_id,
  scopes: config.oauth.scopes,
  expiresAt: Math.floor(Date.now() / 1000) + 300,
  resource: url.href,
});
store.close();

const child = spawn(process.env.DEVSPACE_TEST_EXECUTABLE, ["serve"], {
  env, stdio: ["ignore", "pipe", "pipe"],
});
let output = "";
child.stdout.on("data", chunk => { output += chunk; });
child.stderr.on("data", chunk => { output += chunk; });
const exited = once(child, "exit");
let client;
const connect = async () => {
  const connection = new Client({ name: "devspace-package-test", version: "1.0.0" });
  await connection.connect(new StreamableHTTPClientTransport(url, {
    requestInit: { headers: { Authorization: "Bearer " + token } },
  }));
  return connection;
};
const call = async (name, args, conversation = "conversation-a") => {
  const result = await client.callTool({ name, arguments: args, _meta: { "openai/session": conversation } });
  assert.ok(!result.isError, JSON.stringify(result.content));
  assert.ok(result.structuredContent);
  return result.structuredContent;
};
try {
  for (let attempt = 0; ; attempt++) {
    assert.equal(child.exitCode, null, output);
    try {
      if ((await fetch(new URL("/healthz", publicBaseUrl))).ok) break;
    } catch {}
    assert.ok(attempt < 100, output);
    await new Promise(resolve => setTimeout(resolve, 50));
  }
  const denied = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json, text/event-stream" },
    body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "initialize", params: {
      protocolVersion: "2025-03-26", capabilities: {}, clientInfo: { name: "unauthenticated", version: "1.0.0" },
    } }),
  });
  assert.equal(denied.status, 401);
  client = await connect();
  const { workspace_id } = await call("open_workspace", { path: workspace });
  const other = await call("open_workspace", { path: workspace }, "conversation-b");
  assert.equal(typeof workspace_id, "string");
  assert.notEqual(other.workspace_id, workspace_id);
  const outside = await client.callTool({
    name: "open_workspace",
    arguments: { path: root },
    _meta: { "openai/session": "conversation-a" },
  });
  assert.equal(outside.isError, true);
  for (const tty of [false, true]) {
    const result = await call("exec_command", {
      workspace_id, tty, cmd: "printf '%s|%s' \"$DEVSPACE_WORKSPACE_ID\" \"$DEVSPACE_WORKSPACE_ROOT\"",
    });
    assert.equal(result.exit_code, 0, JSON.stringify(result));
    assert.ok(result.result.includes(workspace_id + "|" + workspace), JSON.stringify(result));
  }
  const pending = await call("exec_command", {
    workspace_id, cmd: "printf retained-output; sleep 2; printf completed", yield_time_ms: 0,
  });
  assert.equal(pending.running, true);
  assert.equal(typeof pending.session_id, "number");
  await client.close();
  client = await connect();
  assert.equal((await call("open_workspace", { path: workspace })).workspace_id, workspace_id);
  let finished = pending;
  let processOutput = pending.result;
  for (let attempt = 0; finished.running && attempt < 20; attempt++) {
    finished = await call("write_stdin", {
      workspace_id, session_id: pending.session_id, yield_time_ms: 1000,
    });
    processOutput += finished.result;
  }
  assert.equal(finished.running, false, JSON.stringify(finished));
  assert.equal(finished.exit_code, 0, JSON.stringify(finished));
  assert.ok(processOutput.includes("retained-output"));
  assert.ok(processOutput.includes("completed"));
  const activity = new WorkspaceActivityStore(stateDir, 200);
  try {
    const turns = activity.listTurns(workspace_id);
    assert.ok(turns.some(turn => activity.listToolCalls(turn.id).some(call =>
      call.toolName === "exec_command" && call.conversationScopeId === "conversation-a"
    )));
  } finally {
    activity.close();
  }
} finally {
  await client?.close().catch(() => undefined);
  child.kill("SIGTERM");
}
assert.deepEqual(await exited, [0, null], output);
console.log("DevSpace authenticated MCP, PTY, SQLite and reconnect: ok");
