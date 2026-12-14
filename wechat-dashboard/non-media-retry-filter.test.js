const assert = require('node:assert/strict');
const { canonicalQueueCounts, isMediaPostprocessJob } = require('./server');

const calendarRetry = {
  status: 'retry',
  attempts: 1,
  retry_exhausted: true,
  event: { talker: 'wxid_calendar', content: '周三能否参加活动？' },
};
const imageRetry = {
  status: 'retry',
  attempts: 1,
  retry_exhausted: true,
  event: { media_kind: 'image', media_message_key: 'image-retry' },
};

assert.equal(isMediaPostprocessJob(calendarRetry), false);
assert.equal(isMediaPostprocessJob(imageRetry), true);
assert.deepEqual(canonicalQueueCounts([], [calendarRetry]), {
  newBacklog: 0,
  retryBacklog: 0,
  successCount: 0,
  runningPostprocess: null,
  runnableBacklog: 0,
});
assert.equal(canonicalQueueCounts([], [imageRetry]).retryBacklog, 1);
assert.equal(canonicalQueueCounts([], [imageRetry]).retryActionable, 0);
assert.equal(canonicalQueueCounts([], [imageRetry]).retryTerminal, 1);
const activeRetry = { ...imageRetry, status: 'queued', retry_exhausted: false };
assert.equal(canonicalQueueCounts([], [activeRetry]).retryActionable, 1);
assert.equal(canonicalQueueCounts([], [activeRetry]).retryTerminal, 0);
const pseudoGrant = { ...imageRetry, repair_execution: { pending: true } };
assert.equal(canonicalQueueCounts([], [pseudoGrant]).retryActionable, 0);
assert.equal(canonicalQueueCounts([], [pseudoGrant]).retryTerminal, 1);
console.log('non-media retry filter regression passed');
