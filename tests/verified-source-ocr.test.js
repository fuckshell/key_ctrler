const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {test, after} = require('node:test');

const root = fs.mkdtempSync(path.join(os.tmpdir(), 'wechat-ocr-repair-'));
const queue = path.join(root, 'jobs.json');
process.env.WECHAT_WORKSPACE = root;
process.env.WECHAT_POSTPROCESS_JOB_FILE = queue;
process.env.WECHAT_BACKGROUND_PROVIDER = 'antigravity';
process.env.WECHAT_POSTPROCESS_API_BURST_THRESHOLD = '50';
process.env.WECHAT_CODEX_REPAIR_DIR = path.join(root, 'state/codex-repair');
process.env.WECHAT_CODEX_REPAIR_DRY_RUN = '1';
const ingest = require('../wechat-ingest');
after(() => fs.rmSync(root, {recursive: true, force: true}));

const digest = data => crypto.createHash('sha256').update(data).digest('hex');

function fixture() {
  const source = path.join(root, 'middle.bin');
  const receipt = path.join(root, 'read.json');
  const answer = '领卡';
  fs.writeFileSync(source, 'native middle fixture');
  const file_sha = digest(fs.readFileSync(source));
  fs.writeFileSync(receipt, JSON.stringify({answer, source_sha256: file_sha}));
  const message_key = 'fixture|7|1234567890|42';
  const reason = 'table-row-mapping-incomplete';
  const event = {talker: 'fixture', content: '[图片]', type: 3, ts: 1234567890000,
    media_kind: 'image', media_message_key: message_key, media_captured_tier: 'middle',
    media_canonical_file: source, media_file_sha256: file_sha, media_middle_sha256: file_sha};
  const result = {ok: true, pending: true, calendar: false,
    vision_calendar: {ok: false, reason: 'postprocess-failed', exit_code: 1,
      result: {ok: false, retryable: true, sha: file_sha.slice(0, 12), message_key,
        hint: 'retry-focused-vision', reason, provider_error: reason, diagnostics: {reason}}}};
  const job = {id: 'fixture', status: 'retry', retry_exhausted: true, attempts: 2,
    execution_generation: 3, created_at: new Date(Date.now() - 180000).toISOString(),
    started_at: new Date(Date.now() - 120000).toISOString(), memory_status: 'succeeded',
    last_error: reason, event, result};
  const request = {fix_id: 'verified-source-ocr-v1', expected_attempts: 2, expected_error: reason};
  const proof = {ok: true, fix_id: request.fix_id, job_id: job.id, attempts: 2,
    last_error: reason, before_calendar: true, original_event: structuredClone(event),
    original_result: structuredClone(result), file_sha, message_key, path: source,
    verified_ocr_sha256: digest(answer), read_receipt: {path: receipt, sha256: digest(fs.readFileSync(receipt))}};
  return {job, request, proof};
}

test('a source read cannot authorize a changed message, previous write, or reused repair', () => {
  for (const mutate of [
    ({job}) => job.event.media_message_key = 'changed',
    ({job}) => job.result.calendar = {result: {receipts: [{event_id: 'existing'}]}},
    ({job}) => job.repair_execution_history = [{outcome: 'retry'}],
    ({job}) => job.recovery_execution = {outcome: 'unknown'},
    ({proof}) => proof.before_calendar = false,
    ({proof}) => proof.verified_ocr_sha256 = '',
    ({proof}) => fs.appendFileSync(proof.path, 'changed'),
    ({proof}) => fs.appendFileSync(proof.read_receipt.path, 'changed'),
  ]) {
    const data = fixture();
    mutate(data);
    const original = structuredClone(data.job);
    assert.throws(() => ingest.grantRepair(data.job, data.request, data.proof), /source-ocr-/);
    assert.deepEqual(data.job, original);
  }
});

test('one approved source read survives restart, executes once and stays complete after restart', async t => {
  const {job, request, proof} = fixture();
  ingest.grantRepair(job, request, proof);
  assert.equal(ingest.repairPending(job), true);
  assert.throws(() => ingest.grantRepair(job, request, proof));
  fs.writeFileSync(queue, JSON.stringify({version: 1, jobs: [job]}));
  // Advance past the write coalescing interval when the simulated provider responds.
  let now = Date.now();
  t.mock.method(Date, 'now', () => now);
  const calls = [];
  const result = {ok: true, pending: false, calendar: false,
    vision_calendar: {ok: true, result: {ok: true, reason: 'llm-skip'}}};
  const processPrimary = selected => ingest.processPostprocessJob(selected, {
    postprocess: async event => {
      calls.push(event.postprocess_verified_ocr);
      now += 10000;
      return result;
    },
  });
  for (let restart = 0; restart < 2; restart++) {
    ingest.loadPostprocessJobs();
    await ingest.runPostprocessWorker({processPrimary});
    assert.deepEqual(calls, [{file_sha: proof.file_sha, ocr_sha256: proof.verified_ocr_sha256}]);
    const saved = JSON.parse(fs.readFileSync(queue, 'utf8')).jobs[0];
    assert.equal(saved.status, 'succeeded');
    assert.equal(saved.attempts, 2);
    assert.equal(saved.execution_generation, 4);
    assert.equal(saved.repair_execution.attempts, 1);
    assert.equal(saved.repair_execution.outcome, 'succeeded');
    assert.equal(saved.repair_execution.previous_error, job.last_error);
    assert.equal(ingest.repairPending(saved), false);
    assert.deepEqual(saved.result, result);
    assert.throws(() => ingest.grantRepair(saved, request, proof));
  }
});
