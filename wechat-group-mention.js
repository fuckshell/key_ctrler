/**
 * Group auto-reply gate: only when @me; never on @所有人 broadcasts.
 */
const fs = require("node:fs");
const path = require("node:path");

const ACCOUNTS_PATH =
  process.env.WECHAT_ACCOUNTS_PATH || path.join(__dirname, "wechat-accounts.json");

const { isGroupAtAll, createGroupMentionPolicy } = require("./group-mention-policy");

let _cachedNames = null;
let _cachedWxids = null;

function loadAccounts() {
  try {
    return JSON.parse(fs.readFileSync(ACCOUNTS_PATH, "utf8"));
  } catch {
    return {};
  }
}

function loadAtMeNames() {
  if (_cachedNames) return _cachedNames;
  const extra = (process.env.WECHAT_AT_ME_NAMES || "")
    .split(/[,，;；|]/)
    .map((s) => s.trim())
    .filter(Boolean);
  const accounts = loadAccounts();
  const fromAccounts = [
    accounts.self?.nickname,
    accounts.pc_login?.nickname,
    accounts.test_alt?.nickname,
  ].filter(Boolean);
  _cachedNames = [...new Set([...fromAccounts, ...extra])].filter((n) => n.length >= 2);
  return _cachedNames;
}

function loadSelfWxids(event = {}) {
  if (_cachedWxids && !event.self_wxid && !event.pc_login_wxid) return _cachedWxids;
  const accounts = loadAccounts();
  const ids = new Set(
    [
      event.self_wxid,
      event.pc_login_wxid,
      accounts.self?.wxid,
      accounts.pc_login?.wxid,
    ].filter(Boolean),
  );
  _cachedWxids = ids;
  return ids;
}

const { isGroupAtMe, groupAutoReplyAllowed } = createGroupMentionPolicy(loadSelfWxids, loadAtMeNames);

module.exports = {
  loadAtMeNames,
  loadSelfWxids,
  isGroupAtAll,
  isGroupAtMe,
  groupAutoReplyAllowed,
};
