const assert = require('node:assert/strict');
const { FIX_ID, memorySourceHash } = require('../memory-repair');
const { mediaBacklogCounts, mediaBusinessStatus, canonicalQueueCounts } = require('./server');
assert.equal(mediaBusinessStatus({status:'queued'}), 'new');
assert.equal(mediaBusinessStatus({status:'pending',vision_attempts:1}), null);
assert.equal(mediaBusinessStatus({status:'manual_review'}), null);
assert.equal(mediaBusinessStatus({status:'done'}), 'success');
assert.equal(mediaBusinessStatus({status:'filtered'}), 'success');
assert.equal(mediaBusinessStatus({status:'discarded'}), 'success');
assert.equal(mediaBusinessStatus({status:'discarded',vision_last_error:'aged-out-no-media'}), 'success');
assert.equal(mediaBusinessStatus({status:'pending',vision_last_error:'backlog-quarantined'}), null);
assert.deepEqual(mediaBacklogCounts([]), {newBacklog:0,retryBacklog:0});
assert.deepEqual(mediaBacklogCounts([
  {status:'queued'},
  {status:'ready'},
  {status:'running'},
  {status:'done',vision_attempts:1},
  {status:'filtered'},
]), {newBacklog:3,retryBacklog:0});
console.log('media queue count regression passed');
assert.deepEqual(mediaBacklogCounts([
  {status:'manual_review',vision_attempts:0},
  {status:'manual_review',vision_attempts:9},
  {status:'missing'},
  {status:'discarded',vision_last_error:'aged-out-no-media'},
  {status:'ready'},
]), {newBacklog:1,retryBacklog:0});
// Missing source evidence cannot become completion through a legacy label.
// Retain it in backlog without making it runnable or mutating its history.
const agedRows = [
  {id:'aged-source',status:'discarded',vision_state:'waiting_media',
    vision_attempts:1,vision_last_error:'aged-out-no-media'},
];
const agedBefore = JSON.stringify(agedRows);
const agedCounts = canonicalQueueCounts(agedRows, []);
assert.deepEqual({retry:agedCounts.retryBacklog,success:agedCounts.successCount,
  runnable:agedCounts.runnableBacklog}, {retry:0,success:0,runnable:0});
assert.equal(JSON.stringify(agedRows), agedBefore);
// Legacy failures remain visible without granting another execution attempt.
const legacy = canonicalQueueCounts([
  {status:'manual_review', vision_attempts:9, message_key:'legacy-review'},
  {status:'missing', message_key:'legacy-missing'},
  {status:'needs-review', message_key:'legacy-needs-review'},
  {status:'retry', message_key:'legacy-retry'},
  {status:'repair_required', message_key:'legacy-repair'},
  {status:'manual_review', message_key:'claimed'},
], [
  {status:'retry', attempts:2, retry_exhausted:true, event:{message_key:'claimed'}},
]);
assert.deepEqual({new:legacy.newBacklog,retry:legacy.retryBacklog,runnable:legacy.runnableBacklog},
  {new:0,retry:0,runnable:0});
const identities = canonicalQueueCounts([
  {status:'missing', talker:'chat-a', local_id:0, ts:1000},
  {status:'pending', vision_attempts:2, talker:'chat-b', local_id:7, ts:1000},
  {status:'pending', vision_attempts:2, talker:'chat-a', local_id:7, ts:2000},
  {status:'pending', vision_attempts:2, id:'chat-a|7|1|server', talker:'chat-a', local_id:7, ts:1000},
], [
  {status:'succeeded', event:{talker:'chat-a', local_id:0, ts:1000}},
  {status:'succeeded', event:{talker:'chat-a', local_id:7, ts:1000,
    media_message_key:'chat-a|7|1|server'}},
]);
assert.deepEqual({new:identities.newBacklog,retry:identities.retryBacklog,runnable:identities.runnableBacklog},
  {new:0,retry:0,runnable:0});
const canonical = canonicalQueueCounts([
  {status:'pending', vision_attempts:0, media_message_key:'m1'},
  {status:'pending', vision_attempts:1, media_message_key:'m2'},
  {status:'pending', vision_attempts:0, media_message_key:'m3'},
], [
  {status:'retry', attempts:0, event:{media_message_key:'m2'}},
  {status:'retry', attempts:0, event:{media_message_key:'m4'}},
  {status:'queued', attempts:0, event:{media_message_key:'m5'}},
  {status:'succeeded', event:{media_message_key:'m6'}},
]);
assert.deepEqual({newBacklog:canonical.newBacklog,retryBacklog:canonical.retryBacklog}, {newBacklog:1,retryBacklog:2});
console.log('canonical queue merge regression passed');


// Calendar completion cannot hide a failed or pending people-memory phase.
const memoryJobs = [
  {status:'succeeded', memory_status:'retry', memory_attempts:2, event:{media_kind:'image',message_key:'memory-failed'},
    memory_error:'subscription-cooling-down'},
  {status:'retry', attempts:2, retry_exhausted:true, memory_status:'retry', memory_attempts:2, event:{media_kind:'image'}},
  {status:'succeeded', memory_status:'succeeded', event:{media_kind:'image'}},
  {status:'succeeded', event:{media_kind:'image'}}, // Legacy jobs without a memory phase remain complete.
  {status:'succeeded', memory_status:'queued', memory_attempts:0, event:{media_kind:'image'}},
  {status:'succeeded', memory_status:'running', memory_attempts:1, event:{media_kind:'image'}},
  {status:'succeeded', memory_status:'queued', memory_attempts:1, event:{media_kind:'image'},
    memory_error:'subscription-timeout'},
  {status:'succeeded', memory_status:'deferred', memory_attempts:2, event:{media_kind:'image'}},
];
const memoryBefore = JSON.stringify(memoryJobs);
const memoryCounts = canonicalQueueCounts([
  {status:'pending', vision_attempts:2, message_key:'memory-failed'},
], memoryJobs);
assert.deepEqual({new:memoryCounts.newBacklog,retry:memoryCounts.retryBacklog,
  success:memoryCounts.successCount,runnable:memoryCounts.runnableBacklog},
  {new:2,retry:4,success:2,runnable:3});
assert.equal(memoryCounts.runningPostprocess, memoryJobs[5]);
assert.equal(memoryCounts.retryActionable, 1);
assert.equal(memoryCounts.retryTerminal, 3);
assert.equal(JSON.stringify(memoryJobs), memoryBefore);
const exhaustedMemory = canonicalQueueCounts([], [
  {status:'succeeded', memory_status:'queued', memory_attempts:2, event:{media_kind:'image'}},
]);
assert.deepEqual({retry:exhaustedMemory.retryBacklog,runnable:exhaustedMemory.runnableBacklog},
  {retry:1,runnable:0});

const memorySource = {media_kind:'image', talker:'test', ts:1};
const queuedMemory = {status:'succeeded', event:memorySource, memory_status:'queued',
  memory_attempts:1, memory_next_attempt_at_ms:200};
function checkMemory(overrides, now, actionable, runnable) {
  const job = {...queuedMemory, ...overrides};
  const counts = canonicalQueueCounts([], [job], now);
  assert.equal(counts.retryBacklog, 1);
  assert.equal(counts.retryActionable, actionable);
  assert.equal(counts.retryTerminal, 1-actionable);
  assert.equal(counts.runnableBacklog, runnable);
  return counts;
}
// Sleeping until backoff expires is distinct from being terminal.
checkMemory({}, 199, 1, 0);
checkMemory({}, 200, 1, 1);
const lastAttempt = checkMemory({memory_status:'running', memory_attempts:2}, 199, 1, 1);
assert.equal(lastAttempt.runningPostprocess.memory_status, 'running');
checkMemory({memory_attempts:2, memory_priority_yields:1}, 200, 1, 1);
checkMemory({memory_repair_history:[{fix_id:FIX_ID, attempts:1}]}, 200, 0, 0);
// A valid grant is tied to the source and is usable once, even at the ordinary limit.
const granted = {memory_status:'retry', memory_attempts:2,
  memory_repair:{fix_id:FIX_ID, pending:true, attempts:0, source_hash:memorySourceHash(memorySource)}};
checkMemory(granted, 199, 1, 0);
checkMemory(granted, 200, 1, 1);
checkMemory({...granted, event:{...memorySource, ts:2}}, 200, 0, 0);
checkMemory({...granted, memory_repair:{...granted.memory_repair, attempts:1}}, 200, 0, 0);
checkMemory({...granted, status:'retry', retry_exhausted:true}, 200, 0, 0);

const terminalJob = {
  status:'retry', retry_exhausted:true, attempts:2, last_error:'provider-timeout',
  event:{media_kind:'image', media_message_key:'terminal'},
};
const runningRepair = canonicalQueueCounts([], [{
  ...terminalJob, status:'running', retry_exhausted:false, repair_previous_status:'retry',
}]);
assert.equal(runningRepair.retryTerminal, 0);
assert.equal(runningRepair.runnableBacklog, 1);
assert.equal(runningRepair.retryActionable, 1);
const pseudoGrant = canonicalQueueCounts([], [{
  status:'retry', retry_exhausted:true, attempts:2,
  last_error:'provider-timeout',
  event:{media_kind:'image', media_message_key:'pseudo'},
  repair_execution:{pending:true},
}]);
assert.equal(pseudoGrant.retryActionable, 0);
assert.equal(pseudoGrant.retryTerminal, 1);
const expiredGrant = canonicalQueueCounts([], [{
  status:'retry', retry_exhausted:true, attempts:2,
  last_error:'provider-timeout',
  event:{media_kind:'image', media_message_key:'expired'},
  repair_execution:{pending:true, attempts:0, attempts_before:2,
    fix_id:'verified-provider-retry-v1',
    previous_error:'provider-timeout',
    proof:{ok:true, job_id:'expired', attempts:2,
      last_error:'provider-timeout'}},
  next_attempt_at_ms:Date.now()+86400000,
}]);
assert.equal(expiredGrant.retryActionable, 0);
assert.equal(expiredGrant.retryTerminal, 1);
assert.equal(expiredGrant.runnableBacklog, 0);
console.log('people-memory backlog regression passed');

// The combined backlog includes scheduled retries. The UI must never count
// those a second time under exhausted tasks.
const {test} = require('node:test');
test('media panel separates scheduled retries from exhausted tasks', async () => {
  const app = require('node:fs').readFileSync(require.resolve('./public/app.js'), 'utf8');
  const box = {};
  const queue = [{status:'queued', attempts:1, next_attempt_at_ms:200,
    event:{media_kind:'image', media_message_key:'sleeping'}}];
  const context = {
    $: selector => selector === '#media-status-content' ? box : {},
    api: async () => {
      const counts = canonicalQueueCounts([], queue, 100);
      return {at:100, retry_backlog:counts.retryBacklog,
        retry_actionable:counts.retryActionable, retry_terminal:counts.retryTerminal};
    },
  };
  require('node:vm').runInNewContext(app.slice(app.indexOf('async function loadMediaStatus'),
    app.indexOf('function calendarText')), context);
  await context.loadMediaStatus();
  assert.match(box.innerHTML, /可重试 <b>1</);
  assert.match(box.innerHTML, /待处理失败 <b>0</);
  assert.doesNotMatch(box.innerHTML, /项处理失败/);
  queue.push(terminalJob);
  await context.loadMediaStatus();
  assert.match(box.innerHTML, /可重试 <b>1</);
  assert.match(box.innerHTML, /待处理失败 <b>1</);
  assert.match(box.innerHTML, /1 项处理失败/);
});
