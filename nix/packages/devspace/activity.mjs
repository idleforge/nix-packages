import { AsyncLocalStorage } from 'node:async_hooks';
import { randomUUID } from 'node:crypto';
import { mkdir, lstat, unlink } from 'node:fs/promises';
import { createServer, createConnection } from 'node:net';
import { join } from 'node:path';

const context = new AsyncLocalStorage();
export const activityContext = () => context.getStore();
const identity = value => typeof value === 'string' && value.length > 0 && value.length <= 8192 ? value : undefined;

/** Live provider evidence. No payloads, output buffers or persisted history. */
export class ActivityRegistry {
  constructor({ emit = () => {}, now = Date.now, retentionMs = 86_400_000, maxSessions = 1024, maxOutstanding = 4096 } = {}) {
    this.emit = emit;
    this.now = now;
    this.retentionMs = retentionMs;
    this.maxSessions = maxSessions;
    this.maxOutstanding = maxOutstanding;
    this.serverInstanceId = randomUUID();
    this.observationStartedAt = new Date(now()).toISOString();
    this.sessions = new Map();
    this.calls = new Map();
    this.processes = new Map();
    this.nextCallId = 1;
    this.incomplete = false;
    this.unattributedActivityAt = null;
  }

  prune() {
    for (const [id, session] of this.sessions) {
      if (session.active === 0 && this.now() - session.touchedAt >= this.retentionMs) this.sessions.delete(id);
    }
  }

  session(sessionId) {
    if (!sessionId) return undefined;
    this.prune();
    if (!this.sessions.has(sessionId)) {
      if (this.sessions.size >= this.maxSessions) {
        const idle = [...this.sessions].find(([, value]) => value.active === 0);
        if (idle) this.sessions.delete(idle[0]);
        else {
          this.incomplete = true;
          return undefined;
        }
      }
      this.sessions.set(sessionId, { active: 0, observedSince: new Date(this.now()).toISOString(), touchedAt: this.now(), lastActivity: null });
    }
    return this.sessions.get(sessionId);
  }

  event(event, sessionId, fields = {}) {
    const ts = new Date(this.now()).toISOString();
    const session = this.session(sessionId);
    if (session) {
      session.touchedAt = this.now();
      session.lastActivity = { ts, event, ...fields };
    }
    if (!sessionId) this.unattributedActivityAt = ts;
    try {
      this.emit(event, { ts, serverInstanceId: this.serverInstanceId, sessionId: sessionId ?? null, ...fields });
    } catch {
      this.incomplete = true;
    }
    return ts;
  }

  async capture(tool, args, extra, operation) {
    const sessionId = identity(extra?._meta?.['openai/session']);
    const callId = this.nextCallId++;
    const fields = { callId, tool, ...(typeof args?.workspaceId === 'string' && args.workspaceId.length <= 512 ? { workspaceId: args.workspaceId } : {}) };
    const startedAt = this.event('tool_call_start', sessionId, fields);
    const session = this.session(sessionId);
    if (session) session.active++;
    const tracked = this.calls.size < this.maxOutstanding;
    if (tracked) this.calls.set(callId, { sessionId, ...fields, startedAt });
    else this.incomplete = true;
    return context.run({ sessionId, callId, serverInstanceId: this.serverInstanceId }, async () => {
      try {
        const result = await operation();
        this.event(result?.isError ? 'tool_call_failure' : 'tool_call_result', sessionId, fields);
        return result;
      } catch (error) {
        this.event('tool_call_failure', sessionId, fields);
        throw error;
      } finally {
        this.calls.delete(callId);
        if (session) session.active--;
      }
    });
  }

  observeTools(server) {
    const register = server.registerTool.bind(server);
    server.registerTool = (name, definition, handler) => register(name, definition,
      (args, extra) => this.capture(name, args, extra, () => handler(args, extra)));
  }

  processStarted(process) {
    const sessionId = identity(process.agentRuntimeSessionId);
    const startedAt = this.event('process_start', sessionId, { processSessionId: process.id, workspaceId: process.workspaceId });
    const session = this.session(sessionId);
    if (session) session.active++;
    if (this.processes.size >= this.maxOutstanding) {
      this.incomplete = true;
      return;
    }
    this.processes.set(process.id, { sessionId, session, processSessionId: process.id, workspaceId: process.workspaceId, startedAt, lastOutputAt: null, lastOutputEventMs: -Infinity });
  }

  processOutput(process) {
    const record = this.processes.get(process.id);
    if (!record) return;
    record.lastOutputAt = new Date(this.now()).toISOString();
    if (this.now() - record.lastOutputEventMs >= 1000) {
      this.event('process_output', record.sessionId, { processSessionId: process.id, workspaceId: record.workspaceId });
      record.lastOutputEventMs = this.now();
    }
  }

  processExited(process, exitCode, signal) {
    const record = this.processes.get(process.id);
    this.event('process_exit', identity(process.agentRuntimeSessionId), {
      processSessionId: process.id, workspaceId: process.workspaceId,
      ...(exitCode !== undefined ? { exitCode } : {}), ...(signal !== undefined ? { signal } : {}),
    });
    const session = record?.session ?? this.sessions.get(identity(process.agentRuntimeSessionId));
    if (session) session.active--;
    this.processes.delete(process.id);
  }

  snapshot(requestedId) {
    this.prune();
    const sessionId = identity(requestedId);
    const session = this.sessions.get(sessionId);
    const status = !session ? 'unknown' : this.incomplete || this.unattributedActivityAt ? 'incomplete' : 'observed';
    return {
      schema: 'idleforge.devspace-activity/v1', sessionId: sessionId ?? null, status,
      serverInstanceId: this.serverInstanceId, observedAt: new Date(this.now()).toISOString(),
      observationStartedAt: this.observationStartedAt,
      sessionObservedSince: session?.observedSince ?? null,
      coverage: { tools: 'registered-handlers', processes: 'managed-pipe-and-pty', inference: false, detachedDescendants: false },
      retentionMs: this.retentionMs, maxSessions: this.maxSessions, maxOutstanding: this.maxOutstanding,
      capacityOrInstrumentationLoss: this.incomplete, unattributedActivityAt: this.unattributedActivityAt,
      unattributedOutstandingCalls: [...this.calls.values()].filter(call => !call.sessionId).length,
      unattributedRunningProcesses: [...this.processes.values()].filter(process => !process.sessionId).length,
      lastActivity: session?.lastActivity ?? null,
      // Unknown/incomplete arrays are partial evidence, never a known-zero proof.
      outstandingCalls: [...this.calls.values()].filter(call => sessionId && call.sessionId === sessionId).map(({ sessionId, ...call }) => call),
      runningProcesses: [...this.processes.values()].filter(process => sessionId && process.sessionId === sessionId)
        .map(({ sessionId, session, lastOutputEventMs, ...process }) => process),
    };
  }
}

const socketPath = stateDir => join(stateDir, 'activity', 'status.sock');

/** Private local IPC. A failed diagnostic server leaves command execution intact. */
export async function serveActivity(stateDir, registry) {
  await mkdir(join(stateDir, 'activity'), { recursive: true, mode: 0o700 });
  const directory = await lstat(join(stateDir, 'activity'));
  if (!directory.isDirectory() || (directory.mode & 0o077)) throw new Error('Activity directory must be private');
  const path = socketPath(stateDir);
  try {
    const existing = await lstat(path);
    if (!existing.isSocket()) throw new Error('Activity path is not a socket');
    const error = await new Promise(resolve => {
      const probe = createConnection(path);
      probe.setTimeout(500, () => { probe.destroy(); resolve(null); });
      probe.on('connect', () => { probe.destroy(); resolve(null); });
      probe.on('error', resolve);
    });
    if (error?.code !== 'ECONNREFUSED') throw new Error('Activity socket is already in use');
    await unlink(path);
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }
  const sockets = new Set();
  const server = createServer(socket => {
    sockets.add(socket);
    const deadline = setTimeout(() => socket.destroy(), 1000);
    socket.on('close', () => { clearTimeout(deadline); sockets.delete(socket); });
    socket.on('error', () => {});
    socket.setEncoding('utf8');
    let input = '';
    socket.on('data', data => {
      input += data;
      if (Buffer.byteLength(input) > 16384) return socket.destroy();
      if (!input.includes('\n')) return;
      socket.pause();
      try {
        const request = JSON.parse(input.split('\n', 1)[0]);
        socket.end(JSON.stringify(registry.snapshot(request.sessionId)) + '\n');
      } catch { socket.destroy(); }
    });
  });
  server.maxConnections = 32;
  await new Promise((resolve, reject) => server.listen(path, resolve).once('error', reject));
  server.on('error', () => { registry.incomplete = true; });
  return { close: () => new Promise(resolve => {
    for (const socket of sockets) socket.destroy();
    server.close(resolve);
  }) };
}

export async function queryActivity(stateDir, sessionId) {
  const unavailable = () => ({ schema: 'idleforge.devspace-activity/v1', status: 'unavailable', sessionId, observedAt: new Date().toISOString() });
  if (!identity(sessionId)) return { ...unavailable(), status: 'unknown' };
  return new Promise(resolve => {
    const socket = createConnection(socketPath(stateDir));
    let output = '';
    const finish = result => { clearTimeout(deadline); socket.destroy(); resolve(result); };
    const deadline = setTimeout(() => finish(unavailable()), 1500);
    socket.setEncoding('utf8');
    socket.on('error', () => finish(unavailable()));
    socket.on('connect', () => socket.write(JSON.stringify({ sessionId }) + '\n'));
    socket.on('data', data => {
      output += data;
      if (Buffer.byteLength(output) > 2_000_000) return finish(unavailable());
      if (!output.includes('\n')) return;
      try {
        const result = JSON.parse(output.split('\n', 1)[0]);
        finish(result.schema === 'idleforge.devspace-activity/v1' && result.sessionId === sessionId ? result : unavailable());
      } catch { finish(unavailable()); }
    });
    socket.on('end', () => { if (!output.includes('\n')) finish(unavailable()); });
  });
}
