const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {test, after} = require('node:test');

const root = fs.mkdtempSync(path.join(os.tmpdir(), 'postprocess-wakeup-'));
process.env.WECHAT_WORKSPACE = root;
process.env.WECHAT_POSTPROCESS_JOB_FILE = path.join(root, 'state/jobs.json');
process.env.WECHAT_CALENDAR_EXECUTOR = 'gemini-api';
const {enqueuePostprocess, runPostprocessWorker} = require('../wechat-ingest');
after(() => fs.rmSync(root, {recursive: true, force: true}));

test('a new message persists and schedules ordinary processing exactly once', () => {
  // Capture the scheduling boundary so this test cannot launch a real model,
  // replay a live message, or write outside its temporary workspace.
  const immediate = global.setImmediate;
  const scheduled = [];
  global.setImmediate = (callback) => { scheduled.push(callback); };
  try {
    const event = {talker: 'fixture', local_id: 1, ts: 1000, type: 1,
      content: 'synthetic fixture'};
    const accepted = enqueuePostprocess(event);
    assert.equal(accepted.duplicate, false);
    assert.equal(scheduled.length, 1);
    assert.equal(typeof scheduled[0], 'function');
    const duplicate = enqueuePostprocess(event);
    assert.equal(duplicate.duplicate, true);
    assert.equal(scheduled.length, 1);
    const saved = JSON.parse(fs.readFileSync(process.env.WECHAT_POSTPROCESS_JOB_FILE, 'utf8'));
    assert.equal(saved.jobs.length, 1);
    assert.equal(saved.jobs[0].attempts, 0);
    assert.equal(saved.jobs[0].status, 'queued');
  } finally {
    global.setImmediate = immediate;
  }
});

test('a ready postprocess job arms a timer at the provider cooldown deadline', async () => {
  const backoff = path.join(root, 'state/gemini-provider-backoff.json');
  const now = Date.now();
  const cooldown = 120000;
  fs.mkdirSync(path.dirname(backoff), {recursive: true});
  fs.writeFileSync(backoff, JSON.stringify({accounts: {fixture: {
    provider_status: 'RESOURCE_EXHAUSTED', retry_after: (now + cooldown) / 1000,
  }}}));
  const originalNow = Date.now;
  const originalTimeout = global.setTimeout;
  const originalImmediate = global.setImmediate;
  const delays = [];
  Date.now = () => now;
  global.setTimeout = (callback, delay) => {
    delays.push(delay);
    return {unref() {}};
  };
  try {
    global.setImmediate = () => {};
    const {job} = enqueuePostprocess({talker: 'cooldown-fixture', local_id: 1, ts: now, type: 1,
      content: 'synthetic cooldown fixture'});
    // Enqueue may arm a separate batched persistence timer. Observe only
    // timers scheduled by the worker and inspect the live job as well.
    delays.length = 0;
    const originalJob = structuredClone(job);
    const before = fs.readFileSync(process.env.WECHAT_POSTPROCESS_JOB_FILE, 'utf8');
    global.setImmediate = () => { delays.push(0); };
    await runPostprocessWorker({processPrimary: async () => assert.fail('provider is cooling down')});
    assert.deepEqual(delays, [cooldown]);
    assert.deepEqual(job, originalJob);
    assert.equal(fs.readFileSync(process.env.WECHAT_POSTPROCESS_JOB_FILE, 'utf8'), before);
  } finally {
    Date.now = originalNow;
    global.setTimeout = originalTimeout;
    global.setImmediate = originalImmediate;
    fs.unlinkSync(backoff);
  }
});
