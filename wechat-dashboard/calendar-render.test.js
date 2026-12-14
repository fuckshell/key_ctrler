const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const app = fs.readFileSync(path.join(__dirname, "public/app.js"), "utf8");
const context = {};
vm.runInNewContext(
  app.slice(app.indexOf("function calendarText"), app.indexOf("function ensureTrainingDraft")) +
  app.slice(app.indexOf("function escapeHtml"), app.indexOf("function initChat")),
  context,
);

// A stored relevance flag must not shadow the task's real description.
const todo = { id: "test", title: "年度表格", my_work: true, content: "填写并提交 <表格>" };
const html = context.renderTodoItem(todo);
assert.match(html, /填写并提交 &lt;表格&gt;/);
assert.doesNotMatch(html, /value="true"/);
assert.match(context.renderTodoItem({ ...todo, my_work: "整理旧表" }), /整理旧表/);
assert.match(context.renderTodoItem({ ...todo, system_kind: "training_recommendation" }), /填写并提交/);
assert.doesNotThrow(() => context.renderTodoItem(todo, { done: true }));

for (const value of [true, false, 42, {}, [], null, undefined]) {
  const row = { id: "test", title: "test", my_work: value, content: value, description: value };
  assert.doesNotThrow(() => context.renderTodoItem(row));
  assert.doesNotThrow(() => context.renderCalendarEvent(row));
}
const event = context.renderCalendarEvent({ id: "test", description: {}, content: "正文 <说明>" });
assert.match(event, /正文 &lt;说明&gt;/);
assert.doesNotMatch(event, /\[object Object\]/);
console.log("Calendar rendering regression checks passed");
