import assert from 'node:assert/strict';
import { test } from 'node:test';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createServer } from 'node:net';
import { ActivityRegistry, activityContext, serveActivity, queryActivity } from './activity.mjs';

test('exact identity separates concurrent calls and reconnects without retaining payloads', async () => {
  const events = [];
  const registry = new ActivityRegistry({ emit: (event, fields) => events.push({ event, ...fields }) });
  let finish;
  const operation = registry.capture('exec_command', { workspaceId: 'shared', cmd: 'secret' },
    { _meta: { 'openai/session': 'opaque-a' } }, async () => {
      assert.equal(activityContext().sessionId, 'opaque-a');
      await new Promise(resolve => { finish = resolve; });
      return { structuredContent: { running: true }, content: [{ text: 'secret' }] };
    });
  await registry.capture('read', { workspaceId: 'shared' }, { _meta: { 'openai/session': 'opaque-b' } },
    async () => ({ isError: true }));
  assert.equal(registry.snapshot('opaque-a').outstandingCalls.length, 1);
  assert.equal(registry.snapshot('opaque-b').outstandingCalls.length, 0);
  assert.equal(registry.snapshot('opaque-b').lastActivity.event, 'tool_call_failure');
  finish();
  await operation;
  await registry.capture('read', {}, { _meta: { 'openai/session': 'opaque-a' } }, async () => ({}));
  assert.equal(registry.snapshot('opaque-a').outstandingCalls.length, 0);
  assert.equal(registry.snapshot('not-observed').status, 'unknown');
  assert.equal(JSON.stringify(events).includes('secret'), false);
  assert.ok(events.every(e => e.ts.endsWith('Z')));
});

test('processes stay outstanding after yield and inspection never consumes output', () => {
  let now = 1000;
  const registry = new ActivityRegistry({ now: () => now });
  const process = { id: 7, workspaceId: 'w', agentRuntimeSessionId: 'a' };
  registry.processStarted(process);
  now += 100;
  registry.processOutput(process);
  const first = registry.snapshot('a');
  assert.equal(first.runningProcesses[0].processSessionId, 7);
  assert.equal(first.runningProcesses[0].lastOutputAt, new Date(now).toISOString());
  assert.deepEqual(registry.snapshot('a').runningProcesses, first.runningProcesses);
  registry.processExited(process, 0);
  assert.equal(registry.snapshot('a').runningProcesses.length, 0);
  assert.equal(registry.snapshot('a').lastActivity.event, 'process_exit');
});

test('missing metadata and exceptions never become known zero', async () => {
  const registry = new ActivityRegistry();
  await assert.rejects(registry.capture('read', {}, { _meta: { 'openai/session': 'a' } }, async () => {
    throw new Error('secret');
  }));
  assert.equal(registry.snapshot('a').lastActivity.event, 'tool_call_failure');
  await registry.capture('read', {}, {}, async () => ({}));
  assert.equal(registry.snapshot('a').status, 'incomplete');
  registry.processStarted({ id: 9, workspaceId: 'w' });
  assert.equal(registry.snapshot('a').unattributedRunningProcesses, 1);
  assert.equal(registry.snapshot('').status, 'unknown');
});

test('retention evicts idle sessions, keeps active work, and reports capacity loss', async () => {
  let now = 1000;
  const registry = new ActivityRegistry({ now: () => now, retentionMs: 100, maxSessions: 1, maxOutstanding: 1 });
  registry.processStarted({ id: 1, agentRuntimeSessionId: 'a' });
  now += 1000;
  assert.equal(registry.snapshot('a').runningProcesses.length, 1);
  await registry.capture('read', {}, { _meta: { 'openai/session': 'b' } }, async () => ({}));
  assert.equal(registry.snapshot('a').status, 'incomplete');
  registry.processExited({ id: 1, agentRuntimeSessionId: 'a' }, 0);
  now += 1000;
  assert.equal(registry.snapshot('a').status, 'unknown');
});

test('idle eviction resets coverage and diagnostic log failures preserve tool results', async () => {
  const registry = new ActivityRegistry({ maxSessions: 1, emit: () => { throw new Error('sink unavailable'); } });
  const extra = id => ({ _meta: { 'openai/session': id } });
  assert.equal(await registry.capture('read', {}, extra('a'), async () => 42), 42);
  await registry.capture('read', {}, extra('b'), async () => ({}));
  assert.equal(registry.snapshot('a').status, 'unknown');
  assert.equal(registry.snapshot('b').status, 'incomplete');
  assert.ok(registry.snapshot('b').sessionObservedSince);
});

test('capacity loss is bounded and stays incomplete after outstanding work exits', async () => {
  const registry = new ActivityRegistry({ maxOutstanding: 1 });
  const processes = [1, 2].map(id => ({ id, agentRuntimeSessionId: 'a' }));
  processes.forEach(process => registry.processStarted(process));
  assert.equal(registry.processes.size, 1);
  processes.forEach(process => registry.processExited(process, 0));
  assert.equal(registry.sessions.get('a').active, 0);
  assert.equal(registry.snapshot('a').status, 'incomplete');
});

test('unresponsive IPC yields unavailable instead of a zero-work snapshot', async () => {
  const dir = await mkdtemp(join(tmpdir(), 'devspace-activity-unresponsive-'));
  const sockets = new Set();
  const server = createServer(socket => {
    sockets.add(socket);
    socket.on('close', () => sockets.delete(socket));
  });
  try {
    const { mkdir } = await import('node:fs/promises');
    await mkdir(join(dir, 'activity'));
    await new Promise(resolve => server.listen(join(dir, 'activity/status.sock'), resolve));
    assert.equal((await queryActivity(dir, 'a')).status, 'unavailable');
  } finally {
    for (const socket of sockets) socket.destroy();
    await new Promise(resolve => server.close(resolve));
    await rm(dir, { recursive: true, force: true });
  }
});

test('local status is read-only, bounded, and unavailable after close', async () => {
  const dir = await mkdtemp(join(tmpdir(), 'devspace-activity-test-'));
  const registry = new ActivityRegistry();
  let server;
  try {
    server = await serveActivity(dir, registry);
    await registry.capture('read', {}, { _meta: { 'openai/session': 'a' } }, async () => ({}));
    const result = await queryActivity(dir, 'a');
    assert.equal(result.status, 'observed');
    assert.equal(result.sessionId, 'a');
    assert.equal(result.outstandingCalls.length, 0);
    assert.deepEqual((await queryActivity(dir, 'a')).lastActivity, result.lastActivity);
    await assert.rejects(serveActivity(dir, registry));
    await server.close();
    server = undefined;
    assert.equal((await queryActivity(dir, 'a')).status, 'unavailable');
  } finally {
    await server?.close();
    await rm(dir, { recursive: true, force: true });
  }
});
