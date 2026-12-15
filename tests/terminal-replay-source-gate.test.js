const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const root = fs.mkdtempSync(path.join(os.tmpdir(), 'wechat-terminal-replay-'));
process.env.WECHAT_WORKSPACE = root;
process.env.WECHAT_POSTPROCESS_JOB_FILE = path.join(root, 'jobs.json');
process.env.WECHAT_CODEX_REPAIR_DIR = path.join(root, 'state/codex-repair');
process.env.WECHAT_CODEX_REPAIR_DRY_RUN = '1';
const ingest = require('../wechat-ingest');
test.after(() => fs.rmSync(root, {recursive: true, force: true}));

function baseJob(event) {
  const old = {
    fix_id: 'terminal-resolution-v1', pending: false, outcome: 'retry',
    attempts: 1, attempts_before: 2, proof: {ok: true},
  };
  return {
    id: 'job', status: 'retry', retry_exhausted: true, attempts: 2,
    last_error: 'terminal-resolution-no-new-evidence', event,
    repair_execution: old,
    terminal_resolution_execution: {outcome: 'retry'},
  };
}

test('terminal replay rejects legacy thumbnail masquerading as middle', () => {
  const mediaDir = path.join(root, 'media');
  fs.mkdirSync(mediaDir, {recursive: true});
  const file = path.join(mediaDir, 'image.bin');
  const bytes = Buffer.from('thumbnail-only-fixture');
  fs.writeFileSync(file, bytes);
  const sha = crypto.createHash('sha256').update(bytes).digest('hex');
  const key = 'talker|146|1787709919|1234567890123456789';
  fs.appendFileSync(path.join(root, 'media', 'manifest.jsonl'), JSON.stringify({
    message_key: key, id: key, talker: 'talker', ts: 1787709919000,
    content: '[图片]', placeholder: '[图片]', kind: 'image', status: 'pending',
    vision_state: 'repair_required', file, canonical_file: file,
    file_sha: sha, captured_tier: 'middle',
    thumbnail_sha256: sha, middle_sha256: sha,
  }) + '\n');
  const job = baseJob({talker: 'talker', ts: 1787709919000, type: 3,
    content: '[图片]', media_kind: 'image', media_message_key: key,
    media_file_sha256: sha});
  assert.equal(ingest.terminalReplayInputVerified(job), false);
  assert.equal(ingest.grantTerminalReplay(job), false);
  assert.equal(job.repair_execution.fix_id, 'terminal-resolution-v1');
});

test('terminal replay remains available for non-media jobs', () => {
  const job = baseJob({talker: 'talker', ts: 1, type: 1, content: 'text'});
  assert.equal(ingest.terminalReplayInputVerified(job), true);
  assert.equal(ingest.grantTerminalReplay(job), true);
  assert.equal(job.repair_execution.fix_id, 'terminal-resolution-v2');
});

test('a legacy mapping error allows one source-verified replay without resetting attempts', async () => {
  const mediaDir = path.join(root, 'media');
  fs.mkdirSync(mediaDir, {recursive: true});
  const file = path.join(mediaDir, 'table.bin');
  const bytes = Buffer.from('native-middle-table-fixture');
  fs.writeFileSync(file, bytes);
  const sha = crypto.createHash('sha256').update(bytes).digest('hex');
  const key = 'talker|1490|1794230365|2234567890123456789';
  fs.appendFileSync(path.join(root, 'media', 'manifest.jsonl'), JSON.stringify({
    message_key: key, id: key, talker: 'talker', ts: 1794230365000,
    content: '[图片]', placeholder: '[图片]', kind: 'image', status: 'pending',
    vision_state: 'repair_required', file, canonical_file: file,
    file_sha: sha, captured_tier: 'middle', thumbnail_sha256: 'thumb',
    middle_sha256: sha,
  }) + '\n');
  const job = baseJob({talker: 'talker', ts: 1794230365000, type: 3,
    content: '[图片]', media_kind: 'image', media_message_key: key,
    media_file_sha256: sha});
  job.last_error = 'table-row-mapping-incomplete';
  assert.equal(ingest.terminalReplayInputVerified(job), true);
  const written = structuredClone(job);
  written.result = {calendar: {result: {receipts: [{event_id: 'existing'}]}}};
  assert.equal(ingest.grantTerminalReplay(written), false);

  assert.equal(ingest.grantTerminalReplay(job), true);
  assert.equal(ingest.repairPending(job), true);
  assert.equal(ingest.grantTerminalReplay(job), false);
  assert.equal(job.repair_execution.fix_id, 'terminal-resolution-v2');
  assert.equal(job.repair_execution_history[0].fix_id, 'terminal-resolution-v1');
  assert.equal(job.repair_execution.previous_error, 'table-row-mapping-incomplete');
  assert.equal(job.attempts, 2);
  assert.equal(job.status, 'queued');

  const result = {ok: true, calendar: false,
    vision_calendar: {ok: true, result: {ok: true, reason: 'llm-skip'}}};
  let calls = 0;
  await ingest.processPostprocessJob(job, {postprocess: async event => {
    calls++;
    assert.equal(event.media_message_key, key);
    assert.equal(event.media_file_sha256, sha);
    return result;
  }});
  assert.equal(calls, 1);
  assert.equal(job.status, 'succeeded');
  assert.equal(job.result, result);
  assert.equal(job.attempts, 2);
  assert.equal(job.repair_execution.attempts, 1);
  assert.equal(job.terminal_resolution_replay.outcome, 'succeeded');
  assert.equal(ingest.repairPending(job), false);
  assert.equal(ingest.grantTerminalReplay(job), false);
  assert.equal(ingest.selectPostprocessJob([job], Date.now() + 86400000).job, undefined);
});

test('a historical mapping error is neither a completed read nor a write receipt', () => {
  const reason = 'table-row-mapping-incomplete';
  const vision_calendar = {ok: false, result: {ok: false, reason}};
  for (const failed of [
    {ok: false, vision_calendar},
    {ok: false, pending: true, calendar: false, vision_calendar},
    {ok: false, pending: true, calendar: false,
      vision_calendar: {...vision_calendar, reason: 'postprocess-failed'}},
  ]) {
    const check = ingest.classifyPostprocessResult(failed);
    assert.equal(check.ok, false);
    assert.equal(check.reason, reason);
  }
  const missing = ingest.classifyPostprocessResult({ok: false, vision_calendar,
    calendar: {ok: true, receipt_required: true, candidate_count: 1}});
  assert.equal(missing.ok, false);
  assert.equal(missing.reason, 'calendar-receipt-missing');
  const mixed = ingest.classifyPostprocessResult({ok: false, vision_calendar,
    calendar: {ok: false, result: {ok: false, reason: 'calendar-write-outcome-unknown'}}});
  assert.equal(mixed.ok, false);
  assert.equal(mixed.reason, 'calendar-write-outcome-unknown');
});

test('already persisted v2 grant is blocked before processor execution', async () => {
  const job = baseJob({talker: 'missing', ts: 1, type: 3, content: '[图片]',
    media_kind: 'image', media_message_key: 'missing|1|1|1',
    media_file_sha256: 'a'.repeat(64)});
  job.repair_execution = {
    fix_id: 'terminal-resolution-v2', pending: true, attempts: 0,
    attempts_before: 2, previous_error: 'terminal-resolution-no-new-evidence',
  };
  job.terminal_resolution_replay = {fix_id: 'terminal-resolution-v2'};
  let calls = 0;
  await ingest.processPostprocessJob(job, {postprocess: async () => {
    calls += 1;
    return {ok: true};
  }});
  assert.equal(calls, 0);
  assert.equal(job.status, 'retry');
  assert.equal(job.repair_execution.outcome, 'retry');
  assert.equal(job.terminal_resolution_replay.blocked_reason,
    'terminal-replay-source-not-verified');
});

test('persisted v2 grant cannot execute after an invalid provider response', async () => {
  const job = baseJob({talker: 'missing', ts: 1, type: 3, content: '[图片]',
    media_kind: 'image', media_message_key: 'missing|1|1|1',
    media_file_sha256: 'a'.repeat(64)});
  job.last_error = 'generation-invalid-json';
  job.repair_execution = {
    fix_id: 'terminal-resolution-v2', pending: true, attempts: 0,
    attempts_before: 2, previous_error: 'terminal-resolution-no-new-evidence',
  };
  job.terminal_resolution_replay = {fix_id: 'terminal-resolution-v2'};
  let calls = 0;
  await ingest.processPostprocessJob(job, {postprocess: async () => {
    calls += 1;
    return {ok: true};
  }});
  assert.equal(calls, 0);
  assert.equal(job.status, 'retry');
  assert.equal(job.last_error, 'generation-invalid-json');
  assert.equal(job.repair_execution.outcome, 'retry');
  assert.equal(job.terminal_resolution_replay.blocked_reason,
    'terminal-replay-vision-error-not-replayable');
});

test('v1 terminal receipt preserves the original failure without waking repair', async () => {
  const job = baseJob({talker: 'talker', ts: 1, type: 1, content: 'text'});
  job.last_error = 'generation-invalid-json';
  job.repair_execution = {
    fix_id: 'terminal-resolution-v1', pending: true, attempts: 0,
    attempts_before: 2, previous_error: 'generation-invalid-json',
    proof: {ok: true, job_id: job.id, attempts: 2,
      last_error: 'generation-invalid-json'},
  };
  let calls = 0;
  await ingest.processPostprocessJob(job, {postprocess: async () => {
    calls += 1;
    return {ok: true};
  }});
  assert.equal(calls, 0);
  assert.equal(job.status, 'retry');
  assert.equal(job.last_error, 'generation-invalid-json');
  assert.equal(job.repair_execution.outcome, 'retry');
  assert.equal(job.root_cause_repair_requested_at, undefined);
  assert.match(job.failure_detail, /^terminal-resolution-diagnostic-only:/);
});

test('queue load does not turn a diagnostic v1 receipt into a replay grant', () => {
  const job = baseJob({talker: 'talker', ts: 1, type: 1, content: 'text'});
  job.terminal_resolution_execution = {
    fix_id: 'terminal-resolution-v1', outcome: 'retry',
  };
  fs.writeFileSync(process.env.WECHAT_POSTPROCESS_JOB_FILE, JSON.stringify({
    version: 1, jobs: [job],
  }));
  ingest.loadPostprocessJobs();
  const loaded = JSON.parse(fs.readFileSync(process.env.WECHAT_POSTPROCESS_JOB_FILE, 'utf8'))
    .jobs[0];
  assert.equal(loaded.repair_execution.fix_id, 'terminal-resolution-v1');
  assert.equal(loaded.terminal_resolution_replay, undefined);
});
