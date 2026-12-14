const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const { spawn } = require('node:child_process');

async function main() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'dashboard-sync-test-'));
  const script = path.join(dir, 'pull.py');
  fs.writeFileSync(script, 'import json,time\ntime.sleep(0.2)\nprint(json.dumps({"ok": True}))\n');
  const source = fs.readFileSync(path.join(__dirname, 'server.js'), 'utf8');
  const children = [];
  const context = {
    fs, process, setTimeout, clearTimeout, WORKSPACE: dir, CALENDAR_DASHBOARD_SCRIPT: script,
    spawn: (...args) => { const child = spawn(...args); children.push(child); return child; },
  };
  vm.createContext(context);
  vm.runInContext('let calendarPullJob = null; let calendarPullResult = null;\n' +
    source.slice(source.indexOf('function runPythonJsonAsync('), source.indexOf('async function calendarSummary(')), context);
  try {
    const first = context.startCalendarPull();
    assert.equal(context.startCalendarPull(), first, 'concurrent sync requests share one child');
    let timerRan = false;
    setTimeout(() => { timerRan = true; }, 5);
    assert.equal((await first).ok, true);
    assert.equal(timerRan, true, 'the event loop remains responsive during a pull');
    assert.equal(children.length, 1);
    assert.equal(vm.runInContext('calendarPullJob', context), null);
    assert.equal(vm.runInContext('calendarPullResult.ok', context), true);

    const result = await context.runPythonJsonAsync(script, [], 20);
    assert.equal(result.timeout, true);
    await new Promise(resolve => setTimeout(resolve, 50));
    assert.throws(() => process.kill(children.at(-1).pid, 0), /ESRCH/, 'timed-out child is reaped');
    console.log('Calendar async, shared job, completion status and timeout checks passed');
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
