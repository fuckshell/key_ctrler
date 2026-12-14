const {test} = require('node:test');
const assert = require('node:assert/strict');
const {grantRepair,repairPending} = require('../postprocess-repair');
function fixture() {
  const job={id:'fixture',status:'retry',attempts:2,last_error:'table-row-mapping-incomplete',started_at:'test',
    event:{media_file_sha256:'a'.repeat(64),media_message_key:'fixture'},result:{calendar:false},
    repair_execution:{fix_id:'verified-middle-upgrade-v1',pending:false,outcome:'retry',started_at:'test',
      attempts:2,attempts_before:2,proof:{file_sha:'a'.repeat(64)},
      priority_yield_history:[{dispatch:1,reason:'temporary-new-messages-pending',before_calendar:true}]}};
  const request={fix_id:'verified-merged-header-v1',expected_attempts:2,expected_error:job.last_error};
  const proof={ok:true,fix_id:request.fix_id,job_id:job.id,attempts:2,last_error:job.last_error,
    before_calendar:true,previous_execution_started_at:'test',file_sha:job.event.media_file_sha256,
    message_key:'fixture',source_sha256:'fdb4e52d3ebf4a0975e7785adffe8862014659e01df94779dac13c46383e82af',
    original_event:structuredClone(job.event),original_result:structuredClone(job.result)};
  return {job,request,proof};
}
test('one version-pinned repair preserves lifetime attempts and old execution',()=>{
  const {job,request,proof}=fixture(); const old=structuredClone(job.repair_execution);
  grantRepair(job,request,proof);assert.equal(job.attempts,2);
  assert.deepEqual(job.repair_execution_history,[old]);assert.equal(repairPending(job),true);
  assert.throws(()=>grantRepair(job,request,proof));
});
test('changed sources, outcome, error, result, code or prior use cannot renew repair',()=>{
  for(const mutate of [j=>j.job.event.media_file_sha256='b'.repeat(64),
    j=>j.job.repair_execution.outcome='unknown',j=>j.job.last_error='timeout',
    j=>j.job.result.calendar={ok:true},j=>j.proof.source_sha256='b'.repeat(64),
    j=>j.job.repair_execution_history=[{fix_id:j.request.fix_id}],
    j=>j.job.repair_execution.attempts=3,j=>j.proof.before_calendar=false]) {
    const data=fixture();mutate(data);assert.throws(()=>grantRepair(data.job,data.request,data.proof));
  }
});
function cacheFixture() {
  const data=fixture(); const {job,request,proof}=data;
  job.last_error='triage-providers-failed';job.repair_execution.attempts=1;
  job.repair_execution.priority_yield_history=[];
  request.fix_id='verified-flash-cache-v1';request.expected_error=job.last_error;
  Object.assign(proof,{fix_id:request.fix_id,last_error:job.last_error,cache_sha256:'c'.repeat(64),
    source_sha256:'29c09a20a13f018a6137ea247a913c5501d05195d2adb8b625be4cdd9e8474cf'});
  return data;
}
test('verified new Flash cache authorizes once, preserving historical attempts',()=>{
  const {job,request,proof}=cacheFixture();grantRepair(job,request,proof);
  assert.equal(job.attempts,2);assert.equal(job.repair_execution_history[0].attempts,1);
  assert.equal(repairPending(job),true);assert.throws(()=>grantRepair(job,request,proof));
});
test('cache repair rejects stale proof, unknown outcomes, prior grant and changed source',()=>{
  for(const mutate of [d=>d.proof.cache_sha256='',d=>d.job.result.calendar=true,
    d=>d.job.repair_execution.outcome='unknown',d=>d.job.repair_execution.attempts=2,
    d=>d.job.repair_execution_history=[{fix_id:d.request.fix_id}],d=>d.proof.file_sha='b'.repeat(64)]) {
    const data=cacheFixture();mutate(data);assert.throws(()=>grantRepair(data.job,data.request,data.proof));
  }
});

test('invalid JSON can continue once with verified full OCR and unchanged attempts',()=>{
  const {job,request,proof}=cacheFixture();
  job.last_error=request.expected_error=proof.last_error='generation-invalid-json';
  proof.verified_ocr_sha256='d'.repeat(64);
  grantRepair(job,request,proof);
  assert.equal(job.attempts,2);
  assert.equal(job.repair_execution_history[0].fix_id,'verified-middle-upgrade-v1');
  assert.equal(repairPending(job),true);
  assert.throws(()=>grantRepair(job,request,proof));
});
test('invalid JSON without full OCR or with unknown old execution stays blocked',()=>{
  for(const mutate of [d=>delete d.proof.verified_ocr_sha256,
    d=>d.job.repair_execution.outcome='unknown',d=>d.proof.before_calendar=false,
    d=>d.job.repair_execution_history=[{fix_id:d.request.fix_id}]]) {
    const data=cacheFixture();
    data.job.last_error=data.request.expected_error=data.proof.last_error='generation-invalid-json';
    data.proof.verified_ocr_sha256='d'.repeat(64);mutate(data);
    assert.throws(()=>grantRepair(data.job,data.request,data.proof));
  }
});
