/**
 * Shared privacy / retention / media policy (bridge + ingest).
 */
const fs = require("node:fs");
const path = require("node:path");

const WORKSPACE_WECHAT =
  process.env.WECHAT_WORKSPACE ||
  path.join(require("node:os").homedir(), ".openclaw/workspace-wechat");
const ACCESS_POLICY_PATH =
  process.env.WECHAT_ACCESS_POLICY ||
  path.join(WORKSPACE_WECHAT, "privacy/access_policy.json");

const DAY_MS = 24 * 60 * 60 * 1000;

const RETENTION_DEFAULTS = {
  work: 1095,
  private: 730,
  spam: 30,
};

const DEFAULT_CATEGORIES = {
  preset: ["广告", "工作", "爱好", "私人"],
  custom: [],
};

const MEDIA_DEFAULTS = {
  accept_images: true,
  accept_video: true,
  accept_files: true,
  accept_audio: true,
  distill: true,
  vision: {
    allow_gemini: true,
    local_only: false,
    priority: 1,
  },
};

const POOL_VISION_PRIORITY = { work: 0, private: 1, spam: 2 };

const WXID_LIKE_RE = /^wxid_[0-9a-z]+$/i;
const CHATROOM_RE = /@chatroom$/i;
const OPENIM_RE = /@openim$/i;

const ACCOUNTS_PATH =
  process.env.WECHAT_ACCOUNTS_JSON ||
  path.join(__dirname, "wechat-accounts.json");

const DISPLAY_NAMES_PATH = path.join(WORKSPACE_WECHAT, "privacy/display_names.json");

let contactNicknamesCache = null;
let displayNamesCache = null;
let displayIdentitiesCache = null;
let displayNamesMtime = 0;

function isGenericLabel(name) {
  const t = String(name || "").trim();
  return !t || t === "未配置" || t === "默认" || t === "群聊" || t === "联系人" || t === "对方" || t === "企业微信" || t === "我";
}

const SYSTEM_TALKER_NAMES = {
  notifymessage: "服务通知",
  weixin: "微信团队",
  filehelper: "文件传输助手",
  brandsessionholder: "订阅号消息",
  brandservicesessionholder: "品牌服务",
  fmessage: "朋友推荐",
  medianote: "语音记事本",
  floatbottle: "漂流瓶",
};

const CONTENT_NAME_HINTS = [
  [/退款|微信支付|支付凭证|微信收款|零钱/, "微信支付"],
  [/投递通知|凭取件码|丰巢/, "丰巢"],
  [/顺丰速运|SF\d{10,}/, "顺丰速运"],
];

function inferNameFromContent(talker, lastContent = "") {
  const wx = loadWeChatDisplayNames();
  if (wx[talker] && !isGenericLabel(wx[talker])) return wx[talker];
  if (SYSTEM_TALKER_NAMES[talker]) return SYSTEM_TALKER_NAMES[talker];
  const blob = String(lastContent || "");
  for (const [re, name] of CONTENT_NAME_HINTS) {
    if (re.test(blob)) return name;
  }
  if (/^gh_/.test(talker || "")) return wx[talker] || "服务号";
  return "";
}

function cleanDisplayName(value) {
  return String(value || "").trim().replace(/^\d{4}-\d{2}-\d{2}\s+/, "").trim();
}

const HIDDEN_GROUP_LIST_TALKERS = new Set([
  "brandservicesessionholder",
  "brandsessionholder",
  "notifymessage",
  "fmessage",
  "medianote",
  "floatbottle",
]);

function isHiddenFromGroupList(talker) {
  const t = String(talker || "").trim();
  if (!t || HIDDEN_GROUP_LIST_TALKERS.has(t)) return true;
  if (t === "unknown") return true;
  return false;
}

function loadWeChatDisplayNames() {
  try {
    const stat = fs.statSync(DISPLAY_NAMES_PATH);
    if (displayNamesCache && stat.mtimeMs === displayNamesMtime) return displayNamesCache;
    const data = JSON.parse(fs.readFileSync(DISPLAY_NAMES_PATH, "utf8"));
    displayNamesCache = data.names || data || {};
    displayIdentitiesCache = data.identities || {};
    displayNamesMtime = stat.mtimeMs;
    return displayNamesCache;
  } catch {
    return {};
  }
}

function loadWeChatIdentities() {
  loadWeChatDisplayNames();
  return displayIdentitiesCache || {};
}

/** Merge bridge manual names + synced WeChat contact names + policy talker labels. */
function buildExtraNames(extraNames = {}) {
  const policy = loadAccessPolicy();
  const merged = {
    ...loadWeChatDisplayNames(),
    ...loadBridgeDisplayNames(),
    ...(policy.display_name_overrides || {}),
    ...extraNames,
  };
  for (const [talker, cfg] of Object.entries(policy.talkers || {})) {
    const label = cfg?.label;
    if (label && !isWxidLike(label) && !isGenericLabel(label)) merged[talker] = label;
  }
  for (const cfg of Object.values(policy.group_hints || {})) {
    const label = cfg?.label;
    if (label && !isWxidLike(label) && !isGenericLabel(label)) {
      for (const [talker, name] of Object.entries(merged)) {
        if (name === label || name.includes(label.slice(0, 8))) merged[talker] = label;
      }
    }
  }
  return merged;
}

function bestNameFromTranscript(talker) {
  const file = path.join(WORKSPACE_WECHAT, "exports/live", `${talker}.jsonl`);
  if (!fs.existsSync(file)) return "";
  try {
    const lines = fs.readFileSync(file, "utf8").trim().split("\n").slice(0, 30);
    for (const line of lines) {
      const row = JSON.parse(line);
      if (row.role === "assistant" || row.role === "我") continue;
      const nick = cleanDisplayName(row.nickname);
      if (nick && !isWxidLike(nick) && !isGenericLabel(nick) && nick !== talker) return nick;
    }
  } catch {
    /* ignore */
  }
  return "";
}

function isWxidLike(name) {
  const t = String(name || "").trim();
  if (!t) return false;
  return WXID_LIKE_RE.test(t) || CHATROOM_RE.test(t) || OPENIM_RE.test(t) || /^[0-9]{8,}@/.test(t);
}

function loadContactNicknames() {
  if (contactNicknamesCache) return contactNicknamesCache;
  const map = {};
  try {
    const data = JSON.parse(fs.readFileSync(ACCOUNTS_PATH, "utf8"));
    for (const entry of Object.values(data || {})) {
      if (entry?.wxid && entry?.nickname && !isWxidLike(entry.nickname)) {
        map[entry.wxid] = entry.nickname;
      }
    }
  } catch {
    // optional file
  }
  contactNicknamesCache = map;
  return map;
}

/**
 * Human-readable chat / contact / group name (never raw wxid or chatroom id).
 * context.lastMessage helps identify service accounts (e.g. 微信支付 from 退款通知).
 */
function isLikelySenderHandle(name) {
  const t = String(name || "").trim();
  if (!t || isWxidLike(t) || isGenericLabel(t)) return false;
  if (/[\u4e00-\u9fff]/.test(t)) return false;
  if (t.length > 24) return false;
  return /^[a-z][a-z0-9_]{2,23}$/i.test(t);
}

function displayNameForTalker(talker, nickname = "", extraNames = {}, context = {}) {
  const lastMessage = context.lastMessage || context.lastContent || "";
  const isGroup = CHATROOM_RE.test(talker || "");

  const nick = cleanDisplayName(nickname);
  if (!isGroup && nick && !isWxidLike(nick) && !isGenericLabel(nick)) return nick;

  const merged = buildExtraNames(extraNames);
  if (merged[talker] && !isWxidLike(merged[talker]) && !isGenericLabel(merged[talker])) {
    return cleanDisplayName(merged[talker]);
  }

  if (isGroup && nick && !isWxidLike(nick) && !isGenericLabel(nick) && !isLikelySenderHandle(nick)) {
    return nick;
  }

  const inferred = inferNameFromContent(talker, lastMessage);
  if (inferred && !isGenericLabel(inferred)) return inferred;

  const fromTranscript = bestNameFromTranscript(talker);
  if (fromTranscript) return cleanDisplayName(fromTranscript);

  const policy = resolveTalkerPolicy(talker, nick);
  if (policy.label && !isWxidLike(policy.label) && !isGenericLabel(policy.label)) return policy.label;
  if (policy.matched_hint && !isWxidLike(policy.matched_hint)) return policy.matched_hint;

  const contacts = loadContactNicknames();
  if (contacts[talker]) return contacts[talker];

  if (CHATROOM_RE.test(talker || "")) return "群聊";
  if (OPENIM_RE.test(talker || "")) return "企业微信";
  return "联系人";
}

/** Sender in group messages (wxid → nickname). */
function displayNameForSender(senderWxid, fallback = "", groupTalker = "") {
  const identity = loadWeChatIdentities()[senderWxid] || {};
  const groupCard = (identity.group_cards || []).find((x) => x?.talker === groupTalker)?.name;
  if (groupCard && !isGenericLabel(groupCard)) return cleanDisplayName(groupCard);
  const fb = cleanDisplayName(fallback);
  if (fb && !isWxidLike(fb)) return fb;
  if (identity.remark && !isGenericLabel(identity.remark)) return cleanDisplayName(identity.remark);
  if (identity.nickname && !isGenericLabel(identity.nickname)) return cleanDisplayName(identity.nickname);
  const contacts = loadContactNicknames();
  if (senderWxid && contacts[senderWxid]) return contacts[senderWxid];
  const policy = resolveTalkerPolicy(senderWxid || "", "");
  if (policy.label && !isWxidLike(policy.label) && !isGenericLabel(policy.label)) return policy.label;
  return "群友";
}

function loadAccessPolicy() {
  try {
    const policy = JSON.parse(fs.readFileSync(ACCESS_POLICY_PATH, "utf8"));
    policy.categories = {
      preset: [...(DEFAULT_CATEGORIES.preset || [])],
      custom: [...(policy.categories?.custom || DEFAULT_CATEGORIES.custom || [])],
      ...(policy.categories || {}),
    };
    if (!policy.categories.preset?.length) policy.categories.preset = [...DEFAULT_CATEGORIES.preset];
    policy.talker_categories = policy.talker_categories || {};
    policy.talkers = policy.talkers || {};
    policy.group_hints = policy.group_hints || {};
    policy.retention_defaults = policy.retention_defaults || RETENTION_DEFAULTS;
    return policy;
  } catch {
    return {
      defaults: { mode: "manual", allowed_tiers: ["work"], retention_days: 730, content_pool: "private" },
      categories: { preset: [...DEFAULT_CATEGORIES.preset], custom: [...DEFAULT_CATEGORIES.custom] },
      talkers: {},
      talker_categories: {},
      group_hints: {},
      retention_defaults: RETENTION_DEFAULTS,
    };
  }
}

function matchGroupHint(talker, nickname, groupHints) {
  const hay = `${talker || ""}\t${nickname || ""}`;
  for (const [hint, cfg] of Object.entries(groupHints || {})) {
    if (hay.includes(hint) || talker.includes(hint)) return { hint, cfg };
  }
  return null;
}

function resolveTalkerPolicy(talker, nickname = "") {
  const policy = loadAccessPolicy();
  const defaults = policy.defaults || {};
  const entry = {
    mode: defaults.mode || "manual",
    allowed_tiers: defaults.allowed_tiers || ["work"],
    retention_days: defaults.retention_days ?? RETENTION_DEFAULTS.private,
    content_pool: defaults.content_pool || "private",
    media: { ...MEDIA_DEFAULTS, ...(defaults.media || {}) },
    label: "",
  };

  const matched = matchGroupHint(talker, nickname, policy.group_hints);
  if (matched) Object.assign(entry, matched.cfg, { matched_hint: matched.hint });

  if (policy.talkers?.[talker]) Object.assign(entry, policy.talkers[talker]);

  if (isGenericLabel(entry.label)) entry.label = "";

  const pool = entry.content_pool || entry.tier || "private";
  const poolDefaults = (policy.retention_defaults || RETENTION_DEFAULTS)[pool];
  if (entry.retention_days == null) {
    entry.retention_days =
      typeof poolDefaults === "number" ? poolDefaults : poolDefaults?.days ?? RETENTION_DEFAULTS[pool] ?? 730;
  }

  entry.content_pool = pool;
  entry.media = { ...MEDIA_DEFAULTS, ...(entry.media || {}) };
  const vision = { ...MEDIA_DEFAULTS.vision, ...(entry.media.vision || {}) };
  if (vision.priority == null) vision.priority = POOL_VISION_PRIORITY[pool] ?? 1;
  if (vision.allow_gemini == null) vision.allow_gemini = pool !== "spam";
  if (vision.local_only == null) vision.local_only = pool === "spam" && !vision.allow_gemini;
  entry.media.vision = vision;
  entry.retention_ms = Number(entry.retention_days) * DAY_MS;
  entry.talker = talker;
  return entry;
}

function mediaKindAllowed(policy, kind) {
  const m = policy.media || MEDIA_DEFAULTS;
  if (kind === "image") return m.accept_images !== false;
  if (kind === "video") return m.accept_video !== false;
  if (kind === "file") return m.accept_files !== false;
  if (kind === "audio") return m.accept_audio !== false;
  return true;
}

function shouldSkipMediaEnrich(talker, nickname, kind) {
  const policy = resolveTalkerPolicy(talker, nickname);
  if (!mediaKindAllowed(policy, kind)) {
    return { skip: true, reason: `media-disabled-${kind}`, policy };
  }
  return { skip: false, policy };
}

function retentionCutoffMs(talker, nickname, now = Date.now()) {
  const policy = resolveTalkerPolicy(talker, nickname);
  return now - policy.retention_ms;
}

const BRIDGE_CONFIG_CANDIDATES = [
  path.join(__dirname, "wechat-pc-bridge.wsl.config.json"),
  path.join(__dirname, "wechat-pc-bridge.config.json"),
];

function loadBridgeDisplayNames() {
  for (const p of BRIDGE_CONFIG_CANDIDATES) {
    try {
      const cfg = JSON.parse(fs.readFileSync(p, "utf8"));
      if (cfg?.group_display_names) return cfg.group_display_names;
    } catch {
      /* try next */
    }
  }
  return {};
}

function resolveCategoryForTalker(talker, nickname = "", extraNames = null) {
  const policy = loadAccessPolicy();
  const bridgeNames = extraNames || loadBridgeDisplayNames();
  const tc = policy.talker_categories || {};
  if (tc[talker]) return tc[talker];
  const entry = policy.talkers?.[talker];
  if (entry?.category) return entry.category;
  const label = bridgeNames[talker] || entry?.label || nickname || "";
  for (const [hint, cfg] of Object.entries(policy.group_hints || {})) {
    if (label.includes(hint) || talker.includes(hint)) {
      if (cfg.category) return cfg.category;
      const pool = cfg.content_pool;
      if (pool === "work") return "工作";
      if (pool === "spam") return "广告";
      if (pool === "private") return "私人";
    }
  }
  if (entry?.content_pool === "work") return "工作";
  if (entry?.content_pool === "spam") return "广告";
  return "私人";
}

const REPLY_TIERS = ["off", "work", "friend", "unlimited"];
const REPLY_TIER_LABELS = {
  off: "关闭",
  work: "工作",
  friend: "朋友",
  unlimited: "无限",
};

function getAutoReplySettings() {
  const policy = loadAccessPolicy();
  const ar = policy.auto_reply || {};
  return {
    enabled: ar.enabled !== false,
  };
}

function getStoredReplyTier(talker) {
  const policy = loadAccessPolicy();
  const rt = policy.talkers?.[talker]?.reply_tier;
  if (rt && REPLY_TIERS.includes(rt)) return rt;
  return "off";
}

/** Effective tier at runtime: whitelisted tier only when global auto-reply is on. */
function resolveReplyTierForTalker(talker, nickname = "", extraNames = null) {
  void nickname;
  void extraNames;
  const stored = getStoredReplyTier(talker);
  if (stored === "off") return "off";
  if (!getAutoReplySettings().enabled) return "off";
  return stored;
}

function shouldAutoReplyForTalker(talker, nickname = "", extraNames = null) {
  return resolveReplyTierForTalker(talker, nickname, extraNames) !== "off";
}

function isWhitelistedForAutoReply(talker) {
  return getStoredReplyTier(talker) !== "off";
}

function listWhitelistedTalkers() {
  const policy = loadAccessPolicy();
  const out = [];
  for (const [talker, cfg] of Object.entries(policy.talkers || {})) {
    const tier = cfg?.reply_tier;
    if (tier && tier !== "off" && REPLY_TIERS.includes(tier)) {
      out.push({ talker, reply_tier: tier, label: cfg.label || "" });
    }
  }
  return out;
}

function saveAccessPolicy(policy) {
  sanitizePolicyLabels(policy);
  let base = {};
  try {
    base = JSON.parse(fs.readFileSync(ACCESS_POLICY_PATH, "utf8"));
  } catch {
    /* fresh write */
  }
  const merged = {
    ...base,
    ...policy,
    categories: {
      preset: [...(policy.categories?.preset || base.categories?.preset || DEFAULT_CATEGORIES.preset)],
      custom: [...(policy.categories?.custom || base.categories?.custom || DEFAULT_CATEGORIES.custom)],
    },
    talker_categories: { ...(base.talker_categories || {}), ...(policy.talker_categories || {}) },
    talkers: { ...(base.talkers || {}), ...(policy.talkers || {}) },
    group_hints: { ...(base.group_hints || {}), ...(policy.group_hints || {}) },
    display_name_overrides: {
      ...(base.display_name_overrides || {}),
      ...(policy.display_name_overrides || {}),
    },
    auto_reply: { ...(base.auto_reply || {}), ...(policy.auto_reply || {}) },
    defaults: { ...(base.defaults || {}), ...(policy.defaults || {}) },
    retention_defaults: { ...(base.retention_defaults || RETENTION_DEFAULTS), ...(policy.retention_defaults || {}) },
  };
  fs.mkdirSync(path.dirname(ACCESS_POLICY_PATH), { recursive: true });
  fs.writeFileSync(ACCESS_POLICY_PATH, `${JSON.stringify(merged, null, 2)}\n`, "utf8");
}

function sanitizePolicyLabels(policy) {
  if (policy.defaults && isGenericLabel(policy.defaults.label)) delete policy.defaults.label;
  for (const cfg of Object.values(policy.talkers || {})) {
    if (cfg && isGenericLabel(cfg.label)) delete cfg.label;
  }
}

module.exports = {
  WORKSPACE_WECHAT,
  ACCESS_POLICY_PATH,
  RETENTION_DEFAULTS,
  DAY_MS,
  loadAccessPolicy,
  resolveTalkerPolicy,
  mediaKindAllowed,
  shouldSkipMediaEnrich,
  retentionCutoffMs,
  isWxidLike,
  loadContactNicknames,
  displayNameForTalker,
  displayNameForSender,
  loadBridgeDisplayNames,
  loadWeChatDisplayNames,
  loadWeChatIdentities,
  buildExtraNames,
  resolveCategoryForTalker,
  REPLY_TIERS,
  REPLY_TIER_LABELS,
  getAutoReplySettings,
  resolveReplyTierForTalker,
  getStoredReplyTier,
  isWhitelistedForAutoReply,
  shouldAutoReplyForTalker,
  listWhitelistedTalkers,
  saveAccessPolicy,
  isHiddenFromGroupList,
  SYSTEM_TALKER_NAMES,
};
