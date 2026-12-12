import { readFileSync } from 'node:fs';
import { resolveStateDir } from './config.js';
import { devspaceConfigPath } from './user-config.js';
import { queryActivity } from './activity.mjs';

const sessionId = process.argv[2];
if (!sessionId || process.argv.length !== 3) {
  console.error('Usage: devspace-activity <exact-openai/session>');
  process.exitCode = 2;
} else {
  let result;
  try {
    let config = {};
    if (!process.env.DEVSPACE_STATE_DIR) {
      try { config = JSON.parse(readFileSync(devspaceConfigPath(), 'utf8')); }
      catch (error) { if (error.code !== 'ENOENT') throw error; }
    }
    result = await queryActivity(resolveStateDir(process.env, config), sessionId);
  } catch {
    result = { schema: 'idleforge.devspace-activity/v1', status: 'unavailable', sessionId, observedAt: new Date().toISOString() };
  }
  console.log(JSON.stringify(result));
  process.exitCode = result.status === 'observed' ? 0 : 1;
}
