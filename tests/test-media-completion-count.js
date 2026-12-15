const test=require('node:test'),assert=require('node:assert/strict');
const {canonicalQueueCounts}=require('../wechat-dashboard/server.js');
const event={talker:'fixture',ts:1794300000000,local_id:2,media_kind:'image'};
const media={id:'fixture|old-placeholder',...event,status:'pending',
 attachment_failure_class:'attachment_unresolved',attachment_retry_attempts:1,
 attachment_failure_reason:'resolver-exception:timeout',vision_state:'attachment_resolve_failed'};
test('stale resolver failures do not reopen completed media jobs',()=>{
 const count=canonicalQueueCounts([media],[{id:'job',status:'succeeded',event}]);
 assert.equal(count.retryBacklog,0);assert.equal(count.successCount,1);
});
test('incomplete message and attachment are still one retry',()=>{
 const count=canonicalQueueCounts([media],[{id:'job',status:'retry',event}]);
 assert.equal(count.retryBacklog,1);
});
test('completed attachment and completed calendar remain successful',()=>{
 const count=canonicalQueueCounts([{...media,status:'done',vision_state:'done',vision_last_error:null}],
  [{id:'job',status:'succeeded',event}]);
 assert.equal(count.retryBacklog,0);assert.equal(count.successCount,1);
});
test('two unresolved attachment representations do not count the same message twice',()=>{
 const count=canonicalQueueCounts([media,{...media,id:'fixture|native-id'}],[{id:'job',status:'queued',event}]);
 assert.equal(count.retryBacklog,1);
 assert.equal(count.retryTerminal,1);
 assert.equal(count.newBacklog,0);
});
test('pending people memory already counts the message retry',()=>{
 const count=canonicalQueueCounts([media],[{id:'job',status:'succeeded',event,memory_status:'retry',memory_attempts:2}]);
 assert.equal(count.retryBacklog,1);
});
test('an unmatched audit entry does not add a retry beside new media',()=>{
 const count=canonicalQueueCounts([media,{id:'other',status:'queued'}],[]);
 assert.equal(count.retryBacklog,0);assert.equal(count.newBacklog,1);
});
test('failed attachment upgrades a new message to retry',()=>{
 const count=canonicalQueueCounts([media],[{id:'job',status:'queued',event}]);
 assert.equal(count.retryBacklog,1);assert.equal(count.newBacklog,0);
});
