const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => [...document.querySelectorAll(sel)];

let transcript = [];
let busy = true;
const chatSession = "wechat.dashboard.tab.v1";
const chatInput = $("#chat-input");
let categories = [];
let allGroups = [];
let peopleProfiles = [];
const TIER_LABELS = { off: "关闭", work: "工作", friend: "朋友", unlimited: "无限" };
const ACTIVE_TIERS = ["work", "friend", "unlimited"];

async function api(path, opts = {}) {
  const res = await fetch(path, {
    credentials: "same-origin",
    cache: path.startsWith("/api/media-status") ? "no-store" : (opts.cache || "default"),
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  setConnectionStatus(res.status !== 401 && res.status < 500);
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && !$("#app").classList.contains("hidden")) {
    hide($("#app"));
    show($("#login-screen"));
    stopMediaStatusPolling();
    stopCalendarPolling();
  }
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

function show(el) { el.classList.remove("hidden"); }

function setConnectionStatus(online) {
  const el = $("#connection-status");
  if (!el) return;
  el.classList.toggle("offline", !online);
  el.lastChild.textContent = online ? "已连接" : "未连接";
}
function hide(el) { el.classList.add("hidden"); }

function toast(msg) {
  const el = $("#toast");
  el.textContent = msg;
  show(el);
  clearTimeout(toast._t);
  toast._t = setTimeout(() => hide(el), 2200);
}

function sleep(ms) { return new Promise((resolve) => setTimeout(resolve, ms)); }

async function waitForChatJob(turn, notice) {
  for (;;) {
    const job = await api("/api/chat/jobs/" + encodeURIComponent(turn.id));
    if (job.status === "succeeded") return job.result || {};
    if (job.status === "failed") {
      turn.id = null;
      throw new Error(job.error || "后台任务未完成");
    }
    notice.textContent = job.status === "queued" ? "正在排队…" : "正在处理…";
    await sleep(1600);
  }
}

async function checkAuth() {
  try {
    const me = await api("/api/me");
    if (me.ok) {
      hide($("#login-screen"));
      show($("#app"));
      $("#agent-badge").textContent = me.agent || "";
      $("#login-password").value = "";
      navigate("chat");
      if (!checkAuth.initialized) initChat();
      checkAuth.initialized = true;
      setConnectionStatus(true);
      return;
    }
  } catch {
    /* fall through */
  }
  show($("#login-screen"));
  hide($("#app"));
}

window.addEventListener("offline", () => setConnectionStatus(false));
window.addEventListener("online", () => api("/api/me").catch(() => setConnectionStatus(false)));
$("#login-btn").addEventListener("click", async () => {
  const pw = $("#login-password").value;
  const err = $("#login-error");
  err.classList.add("hidden");
  try {
    await api("/api/login", { method: "POST", body: JSON.stringify({ password: pw }) });
    await checkAuth();
  } catch (e) {
    err.textContent = e.message === "wrong password" ? "密码错误" : e.message;
    err.classList.remove("hidden");
  }
});

$("#login-password").addEventListener("keydown", (e) => {
  if (e.key === "Enter") $("#login-btn").click();
});

$("#logout-btn").addEventListener("click", async () => {
  try {
    await api("/api/logout", { method: "POST" });
    try { sessionStorage.removeItem(chatSession); } catch {}
    location.reload();
  } catch { toast("退出失败，请检查网络后重试"); }
});

function menu(open) {
  $("#sidebar").classList.toggle("open", open);
  $("#menu-mask").classList.toggle("hidden", !open);
  $("#menu-toggle").setAttribute("aria-expanded", String(open));
}
$("#menu-toggle").addEventListener("click", () => menu(!$("#sidebar").classList.contains("open")));
$("#menu-mask").addEventListener("click", () => menu(false));
document.addEventListener("keydown", (e) => { if (e.key === "Escape") menu(false); });

async function navigate(view) {
  const btn = $('.nav-item[data-view="' + view + '"]');
  $$(".nav-item[data-view]").forEach((b) => {
    b.classList.toggle("active", b === btn);
    if (b === btn) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  });
  $("#page-title").textContent = btn.textContent;
  $$(".view").forEach((v) => v.classList.toggle("active", v.id === "view-" + view));
  menu(false);
  stopCalendarPolling();
  stopMediaStatusPolling();
  try {
    if (view === "groups") await loadGroups();
    if (view === "people") await loadPeopleProfiles();
    if (view === "calendar") {
      startMediaStatusPolling();
      startCalendarPolling();
      if (!editingCalendar()) await loadCalendar(true);
    }
    if (view === "autoreply") await loadAutoReply();
    if (view === "upload") await loadUploads();
    if (view === "chat") scrollChat();
  } catch (err) { toast("加载失败：" + err.message); }
}
$$(".nav-item[data-view]").forEach((btn) => btn.addEventListener("click", () => navigate(btn.dataset.view)));

function scrollChat() {
  const box = $("#chat-messages");
  box.scrollTop = box.scrollHeight;
}

function appendMsg(role, content, extraClass = "") {
  hide($(".chat-empty"));
  const div = document.createElement("div");
  div.className = ("msg " + role + " " + extraClass).trim();
  div.textContent = content;
  $("#chat-messages").appendChild(div);
  scrollChat();
  return div;
}

function saveSession() {
  try {
    sessionStorage.setItem(chatSession, JSON.stringify({
      turns: transcript.slice(-24), target: $("#chat-delivery-target").value, draft: chatInput.value,
    }));
  } catch { /* chat also works when storage is disabled */ }
}

function updateComposer() {
  $("#chat-send").disabled = busy || !chatInput.value.trim();
  $("#new-chat").disabled = busy || !transcript.length;
  $("#chat-delivery-target").disabled = busy;
  chatInput.style.height = "auto";
  chatInput.style.height = Math.min(chatInput.scrollHeight, 160) + "px";
}

async function finishTurn(turn, notice, result, delivery = "browser") {
  const status = $("#chat-delivery-status");
  try {
    if (turn.id) result = await waitForChatJob(turn, notice);
    turn.id = null;
    turn.reply = result?.reply || "任务已结束，没有返回内容。";
    notice.classList.remove("thinking");
    notice.textContent = turn.reply;
    saveSession();
    scrollChat();
    if (delivery !== "browser" && result?.reply) {
      status.textContent = "正在同步…";
      try {
        await api("/api/chat/deliver", {
          method: "POST", body: JSON.stringify({ target: delivery, text: result.reply }),
        });
        status.textContent = "已同步到" + $("#chat-delivery-target").selectedOptions[0].text;
      } catch (err) { status.textContent = "同步失败：" + err.message; }
    }
  } catch (err) {
    turn.error = turn.id ? "暂时无法查询结果，刷新可继续查看。" : "处理失败：" + err.message;
    notice.textContent = turn.error;
    notice.className = "msg assistant error";
    saveSession();
  }
}

async function sendChat() {
  const text = chatInput.value.trim();
  if (!text || busy) return;
  busy = true;
  const delivery = $("#chat-delivery-target").value;
  $("#chat-delivery-status").textContent = "";
  const turn = { text };
  const messages = transcript.filter(t => t.reply).slice(-12).flatMap(t => [
    { role: "user", content: t.text }, { role: "assistant", content: t.reply },
  ]);
  messages.push({ role: "user", content: text });
  transcript.push(turn);
  chatInput.value = "";
  updateComposer();
  saveSession();
  appendMsg("user", text);
  const notice = appendMsg("assistant", "正在提交…", "thinking");
  try {
    const result = await api("/api/chat", {
      method: "POST", body: JSON.stringify({ messages, stream: false }),
    });
    if (result.accepted && result.request_id) {
      turn.id = result.request_id;
      saveSession();
    }
    await finishTurn(turn, notice, result, delivery);
  } catch (err) {
    turn.error = "提交结果未确认，请先核对任务状态。" + err.message;
    notice.textContent = turn.error;
    notice.className = "msg assistant error";
    saveSession();
  } finally {
    busy = false;
    updateComposer();
  }
}

$("#chat-send").addEventListener("click", sendChat);
chatInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
    e.preventDefault();
    if (!e.repeat) sendChat();
  }
});
chatInput.addEventListener("input", () => { updateComposer(); saveSession(); });
$("#chat-delivery-target").addEventListener("change", () => {
  $("#chat-delivery-status").textContent = "";
  saveSession();
});
$$("[data-prompt]").forEach(btn => btn.addEventListener("click", () => {
  chatInput.value = [chatInput.value.trim(), btn.dataset.prompt].filter(Boolean).join("\n");
  updateComposer();
  saveSession();
  chatInput.focus();
}));
$("#new-chat").addEventListener("click", () => {
  if (busy) return;
  transcript = [];
  $$(".msg").forEach(el => el.remove());
  show($(".chat-empty"));
  $("#chat-delivery-status").textContent = "";
  updateComposer();
  saveSession();
  chatInput.focus();
});

async function loadCategories() {
  const data = await api("/api/categories");
  categories = data.all || [];
  const chips = $("#category-chips");
  chips.innerHTML = categories.map((c) => `<button type="button" class="chip" aria-pressed="false">${escapeHtml(c)}</button>`).join("");

  const filter = $("#group-filter");
  const cur = filter.value;
  filter.innerHTML =
    `<option value="">全部标签</option>` +
    categories.map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join("");
  filter.value = categories.includes(cur) ? cur : "";
  chips.onclick = (event) => {
    const chip = event.target.closest(".chip");
    if (!chip) return;
    filter.value = chip.textContent === filter.value ? "" : chip.textContent;
    renderGroups();
  };
}

function filteredGroups() {
  const q = ($("#group-search").value || "").trim().toLowerCase();
  const tag = $("#group-filter").value;
  return allGroups.filter((g) => {
    if (tag && g.category !== tag) return false;
    if (!q) return true;
    return (
      g.name.toLowerCase().includes(q) ||
      g.talker.toLowerCase().includes(q) ||
      (g.last_message || "").toLowerCase().includes(q)
    );
  });
}

function renderGroups() {
  $$("#category-chips .chip").forEach(chip => {
    chip.setAttribute("aria-pressed", String(chip.textContent === $("#group-filter").value));
  });
  const groups = filteredGroups();
  const list = $("#groups-list");
  list.innerHTML = groups
    .map((g) => {
      const opts = categories
        .map(
          (c) =>
            `<option value="${escapeHtml(c)}" ${c === g.category ? "selected" : ""}>${escapeHtml(c)}</option>`,
        )
        .join("");
      const enabled = Boolean(g.whitelisted) || (g.reply_tier && g.reply_tier !== "off");
      const tier = enabled ? g.reply_tier || "friend" : "friend";
      const tierRadios = ACTIVE_TIERS.map(
        (t) => `
          <label class="tier-radio ${enabled ? "on" : "off"}">
            <input type="radio" name="tier-${escapeHtml(g.talker)}" value="${t}" ${tier === t ? "checked" : ""} />
            ${TIER_LABELS[t]}
          </label>`,
      ).join("");
      return `
        <div class="group-row" data-talker="${escapeHtml(g.talker)}">
          <div class="group-main">
            <input class="name-input" value="${escapeHtml(g.name)}" title="显示昵称（可编辑）" />
            <div class="group-meta">${g.is_group ? "群聊" : "私聊"}<span class="id-hint" title="${escapeHtml(g.talker)}"> · 详情</span></div>
          </div>
          <select class="cat-select" title="标签分类（与自动回复无关）">${opts}</select>
          <div class="ar-cell">
            <label class="ar-check">
              <input type="checkbox" class="ar-enable" ${enabled ? "checked" : ""} />
              <span>自动回复</span>
            </label>
            <div class="tier-pick">${tierRadios}</div>
          </div>
          <div class="group-preview" title="最近一条消息">${escapeHtml(g.last_message || "—")}</div>
        </div>`;
    })
    .join("");

  const replyN = allGroups.filter((g) => g.whitelisted || (g.reply_tier && g.reply_tier !== "off")).length;
  $("#groups-stats").textContent = `共 ${allGroups.length} 个会话 · 已勾选 ${replyN} 个白名单 · 显示 ${groups.length} 个`;

  list.querySelectorAll(".cat-select").forEach((sel) => {
    sel.addEventListener("change", () => saveGroup(rowFrom(sel), { category: sel.value }));
  });
  list.querySelectorAll(".ar-enable").forEach((cb) => {
    cb.addEventListener("change", () => {
      const row = cb.closest(".group-row");
      const talker = row.dataset.talker;
      if (cb.checked) {
        const checkedTier = row.querySelector('.tier-pick input[type="radio"]:checked')?.value || "friend";
        saveGroup(talker, { auto_reply: true, reply_tier: checkedTier }, { quiet: true });
      } else {
        saveGroup(talker, { auto_reply: false, reply_tier: "off" }, { quiet: true });
      }
    });
  });
  list.querySelectorAll('.tier-pick input[type="radio"]').forEach((radio) => {
    radio.addEventListener("change", () => {
      const row = radio.closest(".group-row");
      const talker = row.dataset.talker;
      const cb = row.querySelector(".ar-enable");
      if (!cb?.checked) {
        cb.checked = true;
        row.querySelectorAll(".tier-radio").forEach((el) => {
          el.classList.remove("off");
          el.classList.add("on");
        });
      }
      saveGroup(talker, { auto_reply: true, reply_tier: radio.value }, { quiet: true });
    });
  });
  list.querySelectorAll(".name-input").forEach((inp) => {
    inp.addEventListener("change", () => saveGroup(rowFrom(inp), { name: inp.value.trim() }));
  });
}

function rowFrom(el) {
  return el.closest(".group-row").dataset.talker;
}

async function saveGroup(talker, patch, opts = {}) {
  try {
    const res = await api(`/api/groups/${encodeURIComponent(talker)}`, {
      method: "PUT",
      body: JSON.stringify(patch),
    });
    if (res.group) {
      const i = allGroups.findIndex((g) => g.talker === talker);
      if (i >= 0) allGroups[i] = res.group;
      else allGroups.push(res.group);
    } else {
      await loadGroups();
      return;
    }
    if (!opts.quiet) renderGroups();
    else {
      const stats = allGroups.filter((g) => g.whitelisted || (g.reply_tier && g.reply_tier !== "off")).length;
      $("#groups-stats").textContent = `共 ${allGroups.length} 个会话 · 已勾选 ${stats} 个白名单 · 显示 ${filteredGroups().length} 个`;
    }
    if (!opts.quiet) toast("已保存");
  } catch (e) {
    toast(`保存失败: ${e.message}`);
    renderGroups();
  }
}

async function loadGroups() {
  await loadCategories();
  const { groups } = await api("/api/groups");
  allGroups = groups || [];
  renderGroups();
}

function filteredPeopleProfiles() {
  const q = ($("#people-search")?.value || "").trim().toLowerCase();
  if (!q) return peopleProfiles;
  return peopleProfiles.filter((profile) =>
    [
      profile.name,
      profile.talker,
      profile.impression,
      profile.search_text,
      ...(profile.aliases || []),
      ...(profile.interaction_style || []),
    ].some((value) => String(value || "").toLowerCase().includes(q)),
  );
}

function renderPeopleProfiles() {
  const list = $("#people-list");
  if (!list) return;
  const profiles = filteredPeopleProfiles();
  $("#people-stats").textContent = `共 ${peopleProfiles.length} 位有私聊语料的联系人 · 当前显示 ${profiles.length} 位 · 排名按有效消息量`;
  if (!profiles.length) {
    list.innerHTML = '<p class="muted">没有匹配的人物档案</p>';
    return;
  }
  list.innerHTML = profiles
    .map((profile) => {
      const relation = profile.closeness
        ? `${profile.closeness}${profile.closeness_confidence ? ` · 置信度 ${profile.closeness_confidence.toFixed(2)}` : ""}`
        : "关系待 Agent 继续观察";
      const aliases = (profile.aliases || []).filter((name) => name && name !== profile.name).slice(0, 8);
      const positions = (profile.positions || [])
        .map((row) => [row.organization, row.title].filter(Boolean).join(" "))
        .filter(Boolean);
      const responsibilities = (profile.responsibilities || [])
        .map((row) => {
          const actions = (row.actions || []).join("、");
          return [row.domain, actions].filter(Boolean).join("：");
        })
        .filter(Boolean);
      const details = [
        ...(profile.relationships || []).map((value) => `关系：${value}`),
        ...(profile.facts || []).map((value) => `事实：${value}`),
        ...positions.map((value) => `现职：${value}`),
        ...responsibilities.map((value) => `职责：${value}`),
      ].slice(-16);
      return `
        <article class="person-card" data-talker="${escapeHtml(profile.talker)}">
          <div class="person-card-head">
            <div class="person-rank">#${profile.rank}</div>
            <div class="person-title">
              <h3>${escapeHtml(profile.name)}</h3>
              <div class="person-relation">${escapeHtml(relation)}</div>
            </div>
            <div class="person-count"><strong>${profile.message_count}</strong><span>条有效语料</span><button type="button" class="person-open">打开</button></div>
          </div>
          <div class="person-stats">
            <span>对方 ${profile.other_count}</span>
            <span>我 ${profile.owner_count}</span>
            <span>最近 ${escapeHtml(profile.last_time || "未知")}</span>
          </div>
          ${(profile.interaction_style || []).length ? `<div class="person-tags">${profile.interaction_style.map((tag) => `<span>${escapeHtml(tag)}</span>`).join("")}</div>` : ""}
          ${aliases.length ? `<div class="person-aliases">同一人别名：${aliases.map(escapeHtml).join("、")}</div>` : ""}
          ${details.length ? `<details class="person-auto-profile"><summary>查看 Agent 已提取档案</summary><ul>${details.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul></details>` : ""}
          <div class="person-impression">
            <label>我的印象 <span>（主观参考）</span></label>
            <textarea class="person-impression-input" maxlength="2000" placeholder="例如：关系很熟，可以直接一点；做事靠谱，但时间经常说得比较随意。">${escapeHtml(profile.impression || "")}</textarea>
            <div class="person-impression-actions">
              <span class="muted">${profile.impression_updated_at ? `更新于 ${escapeHtml(profile.impression_updated_at)}` : "尚未备注"}</span>
              <button type="button" class="btn-sm person-impression-save">保存印象</button>
            </div>
          </div>
        </article>`;
    })
    .join("");

  list.querySelectorAll(".person-impression-save").forEach((button) => {
    button.addEventListener("click", async () => {
      const card = button.closest(".person-card");
      const talker = card?.dataset?.talker;
      const impression = card?.querySelector(".person-impression-input")?.value.trim() || "";
      if (!talker) return;
      button.disabled = true;
      try {
        await api(`/api/people-profiles/${encodeURIComponent(talker)}/impression`, {
          method: "PUT",
          body: JSON.stringify({ impression }),
        });
        const profile = peopleProfiles.find((row) => row.talker === talker);
        if (profile) profile.impression = impression;
        toast(impression ? "印象已保存，Agent 将作为主观参考" : "印象已清除");
        await loadPeopleProfiles();
      } catch (error) {
        toast(`保存失败：${error.message}`);
        button.disabled = false;
      }
    });
  });
  list.querySelectorAll(".person-open").forEach((button) => {
    button.addEventListener("click", () => {
      const talker = button.closest(".person-card")?.dataset?.talker;
      if (talker) openPersonDetail(talker);
    });
  });
  list.querySelectorAll(".person-card").forEach((card) => {
    card.addEventListener("click", (event) => {
      if (event.target.closest("button, textarea, input, summary, details, a, label")) return;
      if (card.dataset.talker) openPersonDetail(card.dataset.talker);
    });
  });
}

async function openPersonDetail(talker) {
  const modal = $("#person-detail-modal");
  const body = $("#person-detail-body");
  if (!modal || !body) return;
  modal.classList.remove("hidden");
  body.innerHTML = '<p class="muted">正在整理人物档案和最近聊天…</p>';
  try {
    const data = await api(`/api/people-profiles/${encodeURIComponent(talker)}`);
    const profile = data.profile || {};
    $("#person-detail-title").textContent = profile.name || "人物详情";
    const aliases = (profile.aliases || []).filter((name) => name && name !== profile.name);
    const messages = profile.recent_messages || [];
    body.innerHTML = `
      <section class="person-detail-section">
        <h3>Agent 对这个人的总结</h3>
        <div class="person-detail-summary">
          ${(profile.agent_summary || []).map((line) => `<p>${escapeHtml(line)}</p>`).join("") || '<p class="muted">暂时没有足够证据形成总结。</p>'}
        </div>
        ${profile.impression ? `<div class="person-detail-impression"><strong>我的印象（主观参考）</strong><p>${escapeHtml(profile.impression)}</p></div>` : ""}
        ${aliases.length ? `<p class="person-detail-aliases">同一人别名：${aliases.map(escapeHtml).join("、")}</p>` : ""}
      </section>
      <section class="person-detail-section">
        <div class="person-detail-chat-head">
          <h3>最近与我聊了什么</h3>
          <span class="muted">最近 ${messages.length} 条有效人工消息</span>
        </div>
        <div class="person-recent-chat">
          ${messages.length ? messages.map((message) => `
            <div class="person-chat-message ${message.side === "owner" ? "owner" : "other"}">
              <div class="person-chat-meta">${escapeHtml(message.role)} · ${escapeHtml(message.time || "")}</div>
              <div>${escapeHtml(message.content || (message.kind === "image" ? "[图片]" : ""))}</div>
            </div>`).join("") : '<p class="muted">暂无可显示的近期文字消息。</p>'}
        </div>
      </section>`;
  } catch (error) {
    body.innerHTML = `<p class="muted">人物详情加载失败：${escapeHtml(error.message)}</p>`;
  }
}

function closePersonDetail() {
  $("#person-detail-modal")?.classList.add("hidden");
}

async function loadPeopleProfiles() {
  const list = $("#people-list");
  if (!list) return;
  list.innerHTML = '<p class="muted">正在统计双方语料并加载档案…</p>';
  try {
    const data = await api("/api/people-profiles");
    peopleProfiles = data.profiles || [];
    renderPeopleProfiles();
  } catch (error) {
    list.innerHTML = `<p class="muted">档案加载失败：${escapeHtml(error.message)}</p>`;
  }
}

$("#people-search")?.addEventListener("input", renderPeopleProfiles);
$("#refresh-people-btn")?.addEventListener("click", loadPeopleProfiles);
document.querySelectorAll("[data-close-person-modal]").forEach((element) => {
  element.addEventListener("click", closePersonDetail);
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !$("#person-detail-modal")?.classList.contains("hidden")) {
    closePersonDetail();
  }
});

$("#group-search").addEventListener("input", renderGroups);
$("#group-filter").addEventListener("change", renderGroups);
$("#refresh-groups-btn").addEventListener("click", loadGroups);

$("#sync-names-btn").addEventListener("click", async () => {
  try {
    toast("正在从微信通讯录同步昵称…");
    await api("/api/sync-names", { method: "POST" });
    await loadGroups();
    toast("昵称已同步");
  } catch (e) {
    toast(`同步失败: ${e.message}`);
  }
});

$("#add-category-btn").addEventListener("click", async () => {
  const name = $("#new-category").value.trim();
  if (!name) return;
  try {
    await api("/api/categories", { method: "POST", body: JSON.stringify({ name }) });
    $("#new-category").value = "";
    await loadGroups();
    toast(`已添加标签「${name}」`);
  } catch (e) {
    toast(e.message);
  }
});

async function apiUpload(path, formData) {
  const res = await fetch(path, { method: "POST", credentials: "same-origin", body: formData });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

async function loadUploads(clearStatus = true) {
  const list = $("#upload-list");
  const status = $("#upload-status");
  if (clearStatus) status.textContent = "";
  try {
    const { uploads } = await api("/api/knowledge/uploads");
    if (!uploads?.length) {
      list.innerHTML = '<p class="muted">暂无上传记录</p>';
      return;
    }
    list.innerHTML = uploads
      .map(
        (u) => `
      <div class="upload-row">
        <div class="upload-row-main">
          <strong>${escapeHtml(u.title || u.original_name || u.file)}</strong>
          <span class="tier-tag">${u.tier === "private" ? "私人" : "工作"}</span>
        </div>
        <div class="upload-row-meta muted">${escapeHtml(u.uploaded_at || "")} · ${escapeHtml(u.original_name || "")}</div>
        ${u.note ? `<div class="upload-row-note">${escapeHtml(u.note)}</div>` : ""}
      </div>`,
      )
      .join("");
  } catch (e) {
    list.innerHTML = `<p class="muted">加载失败: ${escapeHtml(e.message)}</p>`;
  }
}

$("#upload-btn").addEventListener("click", async () => {
  const fileInput = $("#upload-file");
  const status = $("#upload-status");
  const file = fileInput.files?.[0];
  if (!file) {
    toast("请选择文件");
    return;
  }
  const tier = document.querySelector('input[name="upload-tier"]:checked')?.value || "work";
  const fd = new FormData();
  fd.append("file", file);
  fd.append("tier", tier);
  fd.append("title", $("#upload-title").value.trim());
  fd.append("note", $("#upload-note").value.trim());
  status.textContent = "上传中…";
  $("#upload-btn").disabled = true;
  try {
    const res = await apiUpload("/api/knowledge/upload", fd);
    const uploadedName = res.title || res.original_name || file.name;
    status.textContent = res.reindex === "started"
      ? `已入库：${uploadedName}；索引重建中，可立即进行表格精确查询`
      : `已入库：${uploadedName}`;
    toast(`上传成功：${uploadedName}`);
    fileInput.value = "";
    await loadUploads(false);
  } catch (e) {
    status.textContent = `失败: ${e.message}`;
    toast(e.message);
  } finally {
    $("#upload-btn").disabled = false;
  }
});

async function loadAutoReply() {
  const s = await api("/api/auto-reply");
  $("#ar-enabled").checked = s.enabled !== false;
  const list = $("#ar-whitelist");
  const items = s.whitelist || [];
  if (!items.length) {
    list.innerHTML = '<p class="muted">暂无 — 请到「群与标签」页勾选联系人</p>';
  } else {
    list.innerHTML = items
      .map(
        (w) =>
          `<div class="whitelist-row"><span>${escapeHtml(w.name || w.talker)}</span><span class="tier-tag">${TIER_LABELS[w.reply_tier] || w.reply_tier}</span></div>`,
      )
      .join("");
  }
  $("#ar-whitelist-count").textContent = String(s.whitelist_count || items.length);
}

$("#save-ar-btn").addEventListener("click", async () => {
  try {
    await api("/api/auto-reply", {
      method: "PUT",
      body: JSON.stringify({
        enabled: $("#ar-enabled").checked,
        mode: "policy",
      }),
    });
    await loadAutoReply();
    toast("自动回复总开关已保存");
  } catch (e) {
    toast(e.message);
  }
});

let calendarSequence = 0;
let calendarPollTimer = null;
let mediaStatusPollTimer = null;
let trainingDraft = null;

function startMediaStatusPolling() {
  if (mediaStatusPollTimer) return;
  loadMediaStatus();
  mediaStatusPollTimer = setInterval(() => { if (!document.hidden) loadMediaStatus(); }, 5000);
}

function stopMediaStatusPolling() {
  if (mediaStatusPollTimer) {
    clearInterval(mediaStatusPollTimer);
    mediaStatusPollTimer = null;
  }
}

function stopCalendarPolling() {
  if (calendarPollTimer) {
    clearInterval(calendarPollTimer);
    calendarPollTimer = null;
  }
}

function editingCalendar() {
  return Boolean(document.querySelector("#calendar-content .event-edit-form:not(.hidden), #calendar-content .todo-edit-form:not(.hidden)"));
}

function startCalendarPolling() {
  stopCalendarPolling();
  calendarPollTimer = setInterval(() => {
    if (!document.hidden && !editingCalendar()) loadCalendar(false);
  }, 30000);
}

async function loadMediaStatus() {
  const box = $("#media-status-content");
  if (!box) return;
  try {
    const data = await api("/api/media-status");
    const metric = (value) => value != null && Number.isFinite(Number(value))
      ? Number(value).toFixed(1) + "%"
      : "—";
    const task = data.current_task || {};
    const stateLabel = task.state === "waiting" && task.label?.startsWith("等待下次重试") ? "等待下次重试" : { running: "正在处理", idle: "空闲", waiting: "等待处理", blocked: "等待修复" }[task.state] || "状态未知";
    const count = key => Math.max(0, Number(data[key]) || 0);
    const mapping = count("retry_table_mapping");
    const stopped = count("retry_terminal");
    const reason = [
      mapping ? mapping + " 张图片的表格行列未对齐，已达到重试上限。" : "",
      stopped > mapping ? (stopped - mapping) + " 项已停止自动重试，等待核查。" : "",
    ].join(" ");
    box.innerHTML =
      '<div class="media-status-state ' + (task.state === "running" ? "is-running" : "") + '">' +
        '<span class="task-dot"></span>' + stateLabel + '</div>' +
      '<div class="media-status-grid">' +
        '<span>新任务 <b>' + count("new_backlog") + '</b></span>' +
        '<span>可重试 <b>' + count("retry_actionable") + '</b></span>' +
        '<span>已停止自动重试 <b>' + stopped + '</b></span>' +
        '<span>重试记录合计 <b>' + count("retry_backlog") + '</b></span>' +
      '</div>' +
      (reason ? '<div class="media-status-detail">' + reason + '</div>' : "") +
      '<div class="resource-usage">CPU ' + metric(data.cpu_percent) + '　 GPU ' + metric(data.gpu_percent) + '</div>';
    $("#media-status-updated").textContent = "更新 " + new Date(data.at).toLocaleTimeString();
  } catch (e) {
    box.innerHTML = '<span class="error">状态读取失败：' + escapeHtml(e.message) + '</span>';
  }
}
function calendarText(...values) {
  // my_work may be a relevance boolean, rather than a description.
  return values.find((value) => typeof value === "string" && value.trim()) || "";
}

function renderTodoItem(t, { done = false } = {}) {
  const id = escapeHtml(t.id);
  const title = escapeHtml(calendarText(t.title, t.description) || "（无标题）");
  const meta = [
    t.message_time || "",
    t.source || "",
    t.due_date ? `截止 ${t.due_date}` : "",
  ]
    .filter(Boolean)
    .join(" · ");
  const desc = calendarText(t.my_work, t.content, t.description);
  const descShort = desc && desc !== t.title ? escapeHtml(desc.slice(0, 200)) : "";
  const linked = t.feishu_linked ? " feishu-linked" : "";
  const doneCls = done ? " done" : "";
  if (t.system_kind === "training_recommendation") {
    return `
      <div class="cal-item todo-item training-todo" data-id="${id}">
        <div class="todo-row">
          <div class="todo-body">
            <div class="title">${title}</div>
            <div class="time">${escapeHtml(meta)} · 自动滚动 · ${t.feishu_linked ? "已同步飞书" : "等待同步飞书"}</div>
            ${descShort ? `<div class="desc">${descShort}</div>` : ""}
          </div>
        </div>
      </div>`;
  }
  if (done) {
    return `
      <div class="cal-item todo-item${doneCls}${linked}" data-id="${id}">
        <div class="todo-row">
          <div class="todo-body">
            <div class="title">${title}</div>
            <div class="time">${escapeHtml(meta)} · 已完成 ${escapeHtml(t.completed_at || "")}</div>
          </div>
        </div>
      </div>`;
  }
  return `
    <div class="cal-item todo-item${linked}" data-id="${id}">
      <div class="todo-row">
        <input type="checkbox" class="todo-complete" title="标记完成" aria-label="完成">
        <div class="todo-body">
          <div class="title">${title}</div>
          <div class="time">${escapeHtml(meta)}</div>
          ${descShort ? `<div class="desc">${descShort}${desc.length > 200 ? "…" : ""}</div>` : ""}
        </div>
        <div class="todo-actions">
          <button type="button" class="btn-sm todo-edit">编辑</button>
          <button type="button" class="btn-sm danger todo-delete">删除</button>
        </div>
      </div>
      <form class="todo-edit-form hidden">
        <div>
          <label>标题</label>
          <input name="title" value="${escapeHtml(t.title || "")}" required>
        </div>
        <div>
          <label>补充说明</label>
          <textarea name="description">${escapeHtml(calendarText(t.description, t.content))}</textarea>
        </div>
        <div>
          <label>你需要做</label>
          <input name="my_work" value="${escapeHtml(calendarText(t.my_work))}">
        </div>
        <div>
          <label>截止日期</label>
          <input name="due_date" value="${escapeHtml(t.due_date || "")}" placeholder="2026-07-05 或 2026-07-05 18:00">
        </div>
        <div class="todo-actions">
          <button type="submit" class="btn-sm">保存并同步飞书</button>
          <button type="button" class="btn-sm todo-cancel">取消</button>
        </div>
      </form>
    </div>`;
}

function renderCalendarEvent(e) {
  const id = escapeHtml(e.id || "");
  const title = escapeHtml(calendarText(e.title) || "（无标题）");
  const linked = e.feishu_linked ? " feishu-linked" : "";
  const description = calendarText(e.description, e.content);
  return `
    <div class="cal-item calendar-event${linked}" data-id="${id}">
      <div class="todo-row">
        <div class="todo-body">
          <div class="title">${title}</div>
          <div class="time">${escapeHtml(e.start_time || e.message_time || "")} · ${escapeHtml(e.source || "")}</div>
          ${description ? `<div class="desc">${escapeHtml(description.slice(0, 240))}${description.length > 240 ? "…" : ""}</div>` : ""}
        </div>
        <div class="todo-actions"><button type="button" class="btn-sm event-edit">编辑</button></div>
      </div>
      <form class="event-edit-form hidden">
        <div><label>标题</label><input name="title" value="${escapeHtml(e.title || "")}" required></div>
        <div><label>补充说明</label><textarea name="description">${escapeHtml(calendarText(e.description, e.content))}</textarea></div>
        <div class="event-time-grid">
          <div><label>开始时间${e.recurrence ? "（重复系列）" : ""}</label><input name="start_time" value="${escapeHtml(e.series_start_time || e.start_time || "")}" required></div>
          <div><label>结束时间${e.recurrence ? "（重复系列）" : ""}</label><input name="end_time" value="${escapeHtml(e.series_end_time || e.end_time || "")}"></div>
        </div>
        <label class="event-all-day"><input type="checkbox" name="all_day" ${e.all_day ? "checked" : ""}> 全天事件</label>
        <div class="todo-actions">
          <button type="submit" class="btn-sm">保存并同步飞书</button>
          <button type="button" class="btn-sm event-cancel">取消</button>
        </div>
      </form>
    </div>`;
}

function ensureTrainingDraft(training) {
  if (!trainingDraft || trainingDraft.date !== training.date || !trainingDraft.dirty) {
    trainingDraft = {
      date: training.date,
      readiness: training.readiness || "unknown",
      activities: Object.fromEntries(
        (training.activities || []).map((row) => [
          row.id,
          { done: Boolean(row.done), intensity: row.intensity || "unknown" },
        ]),
      ),
      dirty: false,
    };
  }
  return trainingDraft;
}

function renderTrainingCheckins(training) {
  if (!training?.ok) {
    return '<div class="cal-section"><h3>训练打卡</h3><p class="muted">训练记录暂时不可用</p></div>';
  }
  const groups = ["运动", "训练模块"];
  const draft = ensureTrainingDraft(training);
  const readiness = draft.readiness;
  const activities = training.activities || [];
  const modules = training.modules || {};
  const recommendation = training.recommendation || {};
  const nextRecommendation = training.next_recommendation || {};
  const groupHtml = groups
    .map((group) => {
      const rows = activities.filter((row) => row.group === group);
      if (!rows.length) return "";
      return `
        <div class="training-group">
          <div class="training-group-title">${escapeHtml(group)}</div>
          <div class="training-grid">
            ${rows
              .map((row) => {
                const draftRow = draft.activities[row.id] || { done: false, intensity: "unknown" };
                const done = Boolean(draftRow.done);
                const intensity = draftRow.intensity || "unknown";
                const moduleDetail = modules[row.module] || {};
                const exercises = Array.isArray(moduleDetail.exercises) ? moduleDetail.exercises : [];
                const moduleHelp = exercises.length
                  ? `<span class="training-help" tabindex="0" aria-label="查看${escapeHtml(row.label)}具体内容">
                      <span class="training-help-icon" aria-hidden="true">?</span>
                      <span class="training-tooltip" role="tooltip">
                        <strong>${escapeHtml(moduleDetail.day || row.label)}｜${escapeHtml(moduleDetail.name || "训练内容")}</strong>
                        <ul>${exercises.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul>
                      </span>
                    </span>`
                  : "";
                const intensitySelect = row.intensity_select
                  ? `<select class="training-intensity" aria-label="${escapeHtml(row.label)}强度" ${done ? "" : "disabled"}>
                      <option value="unknown" ${intensity === "unknown" ? "selected" : ""}>强度未记</option>
                      <option value="normal" ${intensity === "normal" ? "selected" : ""}>轻/中强度</option>
                      <option value="high" ${intensity === "high" ? "selected" : ""}>高强度</option>
                    </select>`
                  : "";
                return `
                  <div class="training-item ${done ? "checked" : ""}" data-activity="${escapeHtml(row.id)}">
                    <label>
                      <input type="checkbox" class="training-check" ${done ? "checked" : ""}>
                      <span class="training-label">${escapeHtml(row.label)}</span>
                      <span class="training-module">${escapeHtml(row.module)}</span>
                    </label>
                    ${moduleHelp}
                    ${intensitySelect}
                  </div>`;
              })
              .join("")}
          </div>
        </div>`;
    })
    .join("");
  const constraints = (recommendation.constraints || [])
    .map((item) => `<li>${escapeHtml(item)}</li>`)
    .join("");
  return `
    <div class="cal-section training-section">
      <div class="training-header">
        <div>
          <h3>训练打卡</h3>
          <p class="hint">${escapeHtml(training.date)} · 勾选只修改草稿，点击确认后才算完成；每日换新，历史保留，下一项自动同步飞书</p>
        </div>
        <div class="training-commit-actions">
          <button type="button" class="btn-sm" id="training-reset-draft" ${draft.dirty ? "" : "disabled"}>撤销未保存</button>
          <button type="button" id="training-confirm-checkin" ${draft.dirty ? "" : "disabled"}>确认保存今日打卡</button>
        </div>
      </div>
      <div class="training-readiness">
        <label for="training-readiness">肌腱 / 关节状态</label>
        <select id="training-readiness">
          <option value="unknown" ${readiness === "unknown" ? "selected" : ""}>未记录</option>
          <option value="baseline" ${readiness === "baseline" ? "selected" : ""}>已回到基线</option>
          <option value="not_baseline" ${readiness === "not_baseline" ? "selected" : ""}>未回到基线</option>
        </select>
      </div>
      ${groupHtml}
      <p id="training-draft-note" class="training-draft-note ${draft.dirty ? "" : "hidden"}">当前有未保存的选择；Agent 推荐仍以最后一次已确认记录为准。</p>
      <div class="training-advice">
        <strong>自动推荐：${escapeHtml(nextRecommendation.title || "【训练】休息日")}</strong>
        ${nextRecommendation.reason ? `<div class="training-next">${escapeHtml(nextRecommendation.reason)}</div>` : ""}
        ${constraints ? `<ul>${constraints}</ul>` : '<p class="muted">暂无硬约束，由 Agent 结合上下文决定。</p>'}
      </div>
    </div>`;
}

function bindTrainingEvents(root) {
  const markTrainingDraftDirty = () => {
    if (!trainingDraft) return;
    trainingDraft.dirty = true;
    root.querySelector("#training-confirm-checkin")?.removeAttribute("disabled");
    root.querySelector("#training-reset-draft")?.removeAttribute("disabled");
    root.querySelector("#training-draft-note")?.classList.remove("hidden");
  };
  root.querySelectorAll(".training-check").forEach((cb) => {
    cb.addEventListener("change", () => {
      const row = cb.closest(".training-item");
      const activity = row?.dataset?.activity;
      if (!activity || !trainingDraft?.activities[activity]) return;
      trainingDraft.activities[activity].done = cb.checked;
      row.classList.toggle("checked", cb.checked);
      const intensitySelect = row.querySelector(".training-intensity");
      if (intensitySelect) intensitySelect.disabled = !cb.checked;
      markTrainingDraftDirty();
      toast("仅修改草稿，尚未保存");
    });
  });

  root.querySelectorAll(".training-intensity").forEach((select) => {
    select.addEventListener("change", () => {
      const row = select.closest(".training-item");
      const activity = row?.dataset?.activity;
      const checked = row?.querySelector(".training-check")?.checked;
      if (!activity || !checked || !trainingDraft?.activities[activity]) return;
      trainingDraft.activities[activity].intensity = select.value;
      markTrainingDraftDirty();
    });
  });

  root.querySelector("#training-readiness")?.addEventListener("change", (event) => {
    if (!trainingDraft) return;
    trainingDraft.readiness = event.target.value;
    markTrainingDraftDirty();
  });

  root.querySelector("#training-reset-draft")?.addEventListener("click", async () => {
    trainingDraft = null;
    await loadCalendar(false);
    toast("未保存的选择已撤销");
  });

  root.querySelector("#training-confirm-checkin")?.addEventListener("click", async (event) => {
    if (!trainingDraft?.dirty) return;
    const button = event.currentTarget;
    button.disabled = true;
    try {
      await api("/api/calendar/training-checkin", {
        method: "POST",
        body: JSON.stringify({
          date: trainingDraft.date,
          readiness: trainingDraft.readiness,
          activities: Object.entries(trainingDraft.activities).map(([id, value]) => ({ id, ...value })),
        }),
      });
      trainingDraft = null;
      toast("今日打卡已确认保存");
      await loadCalendar(false);
    } catch (err) {
      button.disabled = false;
      toast(err.message);
    }
  });
}

function bindCalendarEvents(root) {
  bindTrainingEvents(root);
  root.querySelectorAll(".event-edit").forEach((btn) => {
    btn.addEventListener("click", () => {
      btn.closest(".calendar-event")?.querySelector(".event-edit-form")?.classList.toggle("hidden");
    });
  });

  root.querySelectorAll(".event-cancel").forEach((btn) => {
    btn.addEventListener("click", () => btn.closest(".event-edit-form")?.classList.add("hidden"));
  });

  root.querySelectorAll(".event-edit-form").forEach((form) => {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const id = form.closest(".calendar-event")?.dataset?.id;
      if (!id) return;
      const fd = new FormData(form);
      const submit = form.querySelector('button[type="submit"]');
      submit.disabled = true;
      try {
        const result = await api(`/api/calendar/events/${encodeURIComponent(id)}`, {
          method: "PATCH",
          body: JSON.stringify({
            title: String(fd.get("title") || "").trim(),
            description: String(fd.get("description") || "").trim(),
            start_time: String(fd.get("start_time") || "").trim(),
            end_time: String(fd.get("end_time") || "").trim(),
            all_day: fd.get("all_day") === "on",
          }),
        });
        form.classList.add("hidden");
        submit.disabled = false;
        toast(result.feishu?.ok === false ? "本地已保存，飞书同步失败" : "日程已保存并同步飞书");
        await loadCalendar(false);
      } catch (err) {
        submit.disabled = false;
        toast(`保存失败：${err.message}`);
      }
    });
  });
  root.querySelectorAll(".todo-complete").forEach((cb) => {
    cb.addEventListener("change", async (e) => {
      const item = e.target.closest(".todo-item");
      const id = item?.dataset?.id;
      if (!id || !e.target.checked) {
        e.target.checked = false;
        return;
      }
      try {
        await api(`/api/calendar/todos/${encodeURIComponent(id)}/complete`, { method: "POST" });
        toast("已标记完成并同步飞书");
        await loadCalendar(true);
      } catch (err) {
        e.target.checked = false;
        toast(err.message);
      }
    });
  });

  root.querySelectorAll(".todo-edit").forEach((btn) => {
    btn.addEventListener("click", () => {
      const form = btn.closest(".todo-item")?.querySelector(".todo-edit-form");
      form?.classList.toggle("hidden");
    });
  });

  root.querySelectorAll(".todo-cancel").forEach((btn) => {
    btn.addEventListener("click", () => {
      btn.closest(".todo-edit-form")?.classList.add("hidden");
    });
  });

  root.querySelectorAll(".todo-delete").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const item = btn.closest(".todo-item");
      const id = item?.dataset?.id;
      if (!id || !confirm("删除此待办？飞书侧也会删除。")) return;
      try {
        await api(`/api/calendar/todos/${encodeURIComponent(id)}`, { method: "DELETE" });
        toast("已删除");
        await loadCalendar(true);
      } catch (err) {
        toast(err.message);
      }
    });
  });

  root.querySelectorAll(".todo-edit-form").forEach((form) => {
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const item = form.closest(".todo-item");
      const id = item?.dataset?.id;
      if (!id) return;
      const fd = new FormData(form);
      const body = {
        title: String(fd.get("title") || "").trim(),
        description: String(fd.get("description") || "").trim(),
        my_work: String(fd.get("my_work") || "").trim(),
        due_date: String(fd.get("due_date") || "").trim(),
      };
      try {
        await api(`/api/calendar/todos/${encodeURIComponent(id)}`, {
          method: "PATCH",
          body: JSON.stringify(body),
        });
        form.classList.add("hidden");
        toast("已保存并同步飞书");
        await loadCalendar(true);
      } catch (err) {
        toast(err.message);
      }
    });
  });
}

async function loadCalendar(syncFeishu = false) {
  const el = $("#calendar-content");
  if (!el) return;
  if (editingCalendar()) { toast("请先保存或取消正在编辑的内容"); return; }
  const seq = ++calendarSequence;
  const syncHint = el.querySelector(".cal-sync-status");
  if (syncHint) syncHint.textContent = syncFeishu ? "正在从飞书同步…" : "刷新中…";

  try {
    const q = syncFeishu ? "?sync=1" : "";
    const data = await api(`/api/calendar${q}`);
    if (seq !== calendarSequence || editingCalendar()) return;
    const { events, events_date, events_error, todos, completed, training, feishu_sync: fs } = data;
    let syncMsg = "";
    if (fs && fs.pending) {
      syncMsg = "飞书同步已在后台进行 · 当前显示本地数据";
    } else if (fs && fs.ok) {
      const cal = fs.calendar || {};
      const tasks = fs.tasks || {};
      const parts = [];
      if (cal.updated) parts.push(`日程更新 ${cal.updated}`);
      if (cal.removed) parts.push(`日程删除 ${cal.removed}`);
      if (tasks.completed) parts.push(`待办完成 ${tasks.completed}`);
      if (tasks.updated) parts.push(`待办更新 ${tasks.updated}`);
      if (tasks.reopened) parts.push(`待办重开 ${tasks.reopened}`);
      if (!parts.length && fs.updated) parts.push(`更新 ${fs.updated}`);
      syncMsg = parts.length ? `飞书→WSL：${parts.join("，")}` : "飞书已与 WSL 同步";
    } else if (fs && !fs.ok) {
      const err =
        fs.calendar?.errors?.[0]?.msg ||
        fs.tasks?.errors?.[0]?.msg ||
        fs.error ||
        fs.reason ||
        "未知";
      syncMsg = fs.reason === "feishu-disabled" ? "飞书未启用 · 仅本地待办" : `飞书同步失败：${err}`;
    } else {
      syncMsg = "本地数据 · 勾选或编辑会同步到飞书";
    }

    let html = `
      <div class="cal-toolbar">
        <span class="cal-sync-status">${escapeHtml(syncMsg)}</span>
        <button type="button" class="btn-sm" id="cal-sync-btn">立即同步飞书</button>
      </div>`;

    html += renderTrainingCheckins(training);

    html += `<div class="cal-section"><h3>今日日程${events_date ? ` · ${escapeHtml(events_date)}` : ""}</h3>`;
    if (events_error) html += `<p class="muted">今日日程加载失败：${escapeHtml(events_error)}</p>`;
    else if (!events?.length) html += '<p class="muted">今天暂无日程</p>';
    else {
      html += events.map((e) => renderCalendarEvent(e)).join("");
    }
    html += "</div>";

    html += '<div class="cal-section"><h3>待办</h3>';
    if (!todos?.length) html += '<p class="muted">暂无待办</p>';
    else html += todos.map((t) => renderTodoItem(t)).join("");
    html += "</div>";

    if (completed?.length) {
      html += '<div class="cal-section"><h3>已完成</h3>';
      html += completed.map((t) => renderTodoItem(t, { done: true })).join("");
      html += "</div>";
    }

    el.innerHTML = html;
    bindCalendarEvents(el);
    $("#cal-sync-btn")?.addEventListener("click", () => loadCalendar(true));
  } catch (e) {
    if (seq !== calendarSequence || editingCalendar()) return;
    el.innerHTML = `<p class="muted">加载失败：${escapeHtml(e.message)}</p>`;
  }
}

function escapeHtml(s) {
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function initChat() {
  try {
    const saved = JSON.parse(sessionStorage.getItem(chatSession) || "{}");
    if (Array.isArray(saved.turns)) transcript = saved.turns;
    if (["browser", "filehelper", "test"].includes(saved.target)) $("#chat-delivery-target").value = saved.target;
    chatInput.value = saved.draft || "";
  } catch {}
  updateComposer();
  recoverChatJobs().finally(() => {
    busy = false;
    updateComposer();
  });
}

async function recoverChatJobs() {
  try {
    const data = await api("/api/chat/jobs");
    for (const job of (data.jobs || []).reverse()) {
      if (!["queued", "running"].includes(job.status) || transcript.some(t => t.id === job.request_id)) continue;
      const last = transcript.at(-1);
      if (last && !last.id && !last.reply && last.text === job.question) last.id = job.request_id;
      else transcript.push({ text: job.question || "之前提交的任务", id: job.request_id });
    }
  } catch { toast("暂时无法读取后台任务"); }
  const pending = [];
  for (const turn of transcript) {
    appendMsg("user", turn.text);
    if (turn.id) {
      const notice = appendMsg("assistant", "正在恢复进度…", "thinking");
      pending.push(finishTurn(turn, notice));
    } else if (turn.reply) appendMsg("assistant", turn.reply);
    else appendMsg("assistant", turn.error || "上次提交结果未确认，请核对后再操作。", "error");
  }
  saveSession();
  await Promise.allSettled(pending);
}

checkAuth();
