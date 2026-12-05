"use strict";

const API = "/api/v2";
const TERMINAL = new Set(["run.completed", "run.partial", "run.needs_input", "run.failed",
  "run.cancelled", "run.interrupted"]);
const EVENT_TYPES = ["run.started", "model.started", "model.responded", "tool.started", "tool.finished",
  "answer.started", "answer.delta", "answer.reset", ...TERMINAL];
const STATE_LABEL = {
  running: "查询中", completed: "已完成", partial: "部分待核实", needs_input: "待你补充",
  failed: "查询失败", cancelled: "已停止", interrupted: "已中断",
};

const state = {
  me: null, csrf: null, conversations: [], conversation: null,
  running: false, activeRun: null, lastSeq: 0, source: null, stopping: false,
  recovery: null, reconnectTimer: null,
  placeholder: null, renaming: null, schema: null, trips: [], openTrip: null, pendingTripRef: null,
  formVersion: null, formSlots: {}, formDirty: new Set(), taskContextId: null, taskTripRef: null,
  waitingChoice: null, choiceVersion: null, choiceExpiryTimer: null, suggestionStates: {}, suggestionOutcomes: new Map(),
};

const $ = (id) => document.getElementById(id);
const log = $("log");
const composerDrafts = new Map();
const cardDrafts = new Map();
const streamViews = new WeakMap();

function currentConversationId() {
  return state.conversation?.id || "";
}

function currentTaskScope() {
  const trip = state.pendingTripRef || state.taskTripRef;
  return JSON.stringify([state.me?.id, currentConversationId(), state.taskContextId, trip?.trip_id, trip?.revision]);
}

function mapNavigationContext() {
  const conditions = [...$("trip-conditions-fields").elements]
    .filter(field => state.formDirty.has(field.name)).map(field => [field.name, field.value]);
  return {composer: $("input").value, tripRef: state.pendingTripRef, conditions,
    conditionVersion: state.formVersion, composerDrafts: [...composerDrafts], skill: $("manual-skill").value};
}

function notifySessionChange() {
  try { localStorage.setItem("travel.auth.changed", crypto.randomUUID()); }
  catch { /* Other tabs also verify the session on focus. */ }
}

async function suggestionVersion(article, suggestion, conversationId) {
  const eligible = () => article.isConnected && conversationId === currentConversationId();
  if (!eligible()) return null;
  if (state.running) throw new Error("请先等待当前查询完成，或回到聊天停止查询。");
  const path = "/conversations/" + encodeURIComponent(conversationId);
  const snapshot = await api(path + "/state");
  if (!eligible()) return null;
  if (suggestion.suggestion_id) {
    syncSuggestionStates(snapshot);
    if (snapshot.suggestion_states?.[suggestion.suggestion_id] !== "ready") return null;
  } else if (suggestion.state_version != null) {
    if (suggestion.state_version !== snapshot.version) return null;
  } else {
    const latest = await api(path + "/runs?limit=1");
    if (latest.items?.[0]?.run_id !== article.dataset.runId) return null;
  }
  const selected = state.pendingTripRef;
  if (!eligible() || suggestion.trip_context_id !== (snapshot.trip_context_id ?? 1)) return null;
  if (selected && (selected.trip_id !== snapshot.trip_ref?.trip_id || selected.revision !== snapshot.trip_ref?.revision)) return null;
  return snapshot.version;
}

function syncSuggestionStates(snapshot) {
  state.suggestionStates = snapshot.suggestion_states || {};
  for (const card of log.querySelectorAll(".task-suggestion[data-suggestion-id]")) {
    const id = card.dataset.suggestionId;
    const status = state.suggestionStates[id];
    const outcome = state.suggestionOutcomes.get(id);
    card.updateTaskStatus(status === "submitted" ? outcome || status : status || outcome || "expired");
  }
}

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (className) node.className = className;
  return node;
}

function button(label, action, className) {
  const item = el("button", label, className);
  item.type = "button";
  item.addEventListener("click", action);
  return item;
}

function timeLabel(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "时间待查";
  return date.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

async function api(path, options = {}) {
  const headers = {};
  if (Number.isSafeInteger(options.expectedVersion)) headers["If-Match"] = '"' + options.expectedVersion + '"';
  if (options.suggestionId) headers["X-Task-Suggestion"] = options.suggestionId;
  if (options.formToken) headers["X-Task-Form"] = options.formToken;
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  if (state.csrf && options.method && options.method !== "GET") {
    headers["X-CSRF-Token"] = state.csrf;
  }
  let response;
  try {
    response = await fetch(API + path, {
      method: options.method || "GET",
      headers,
      credentials: "same-origin",
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
    });
  } catch {
    throw new Error("网络连接中断，请检查连接后重试。");
  }
  const text = await response.text();
  let data = null;
  if (text) {
    try { data = JSON.parse(text); } catch { data = null; }
  }
  if (!response.ok) {
    const reason = {
      DRAFT_VERSION_CONFLICT: "草稿已更新，请重新打开行程。",
      ITINERARY_CONFLICT: "行程有时间或路段冲突，请调整后重试。",
      MODEL_UNAVAILABLE: "旅行助手暂时无法回答，请稍后再试。",
      TASK_FORM_REQUIRED: "表单授权已失效，请关闭后重新打开并确认。",
      UNKNOWNS_NOT_ACCEPTED: "请先确认行程中标出的待核实事项。",
    }[data?.error?.code];
    const message = {
      400: "请检查输入后重试。", 401: "请重新登录。",
      403: "请刷新页面后重试。", 404: "这条记录已不存在。",
      409: "内容已变更，请刷新后重试。", 410: "这项操作已过期。",
      413: "内容太长，请缩短后重试。", 422: "请检查填写的内容。",
      429: "操作过于频繁，请稍后再试。",
    }[response.status];
    const error = new Error(reason || message || "服务暂时无法响应，请稍后再试。");
    error.status = response.status;
    error.code = data && data.error ? data.error.code : null;
    throw error;
  }
  return data;
}

function setStatus(message) { $("status").textContent = message || ""; }
function setSideStatus(message) { $("side-status").textContent = message || ""; }

function showAuth(message) {
  closeStream();
  state.me = null;
  state.csrf = null;
  state.running = false;
  state.stopping = false;
  state.placeholder = null;
  state.conversation = null;
  state.taskContextId = null;
  state.taskTripRef = null;
  composerDrafts.clear();
  cardDrafts.clear();
  state.selectedCandidate = null;
  state.activeRun = null;
  state.formVersion = null;
  state.formDirty.clear();
  state.formSlots = {};
  for (const field of $("trip-conditions-fields").elements) field.value = "";
  $("trip-conditions-status").textContent = "";
  $("trip-conditions").open = false;
  $("manual-skill").value = "";
  $("manual-skill").dispatchEvent(new Event("change"));
  $("rename-form").hidden = true;
  state.renaming = null;
  state.waitingChoice = null;
  state.choiceVersion = null;
  clearTimeout(state.choiceExpiryTimer);
  $("app").hidden = true;
  $("auth").hidden = false;
  $("fatal").hidden = true;
  log.replaceChildren();
  $("trip-view").replaceChildren();
  $("trip-view").hidden = true;
  state.openTrip = null;
  state.pendingTripRef = null;
  $("input").value = "";
  clearRetry();
  setStatus("");
  setSideStatus("");
  $("auth-status").textContent = message || "";
  $("auth-username").focus();
}

function showFatal(message) {
  $("fatal").hidden = false;
  $("fatal").textContent = message;
}

function reportError(error) {
  if (error && error.status === 401) {
    showAuth("登录已过期，请重新登录。");
    return;
  }
  setStatus(error && error.message ? error.message : "操作失败，请重试。");
}

function nearBottom() {
  return log.scrollHeight - log.scrollTop - log.clientHeight < 96;
}

function scrollToBottom(force) {
  if (force || nearBottom()) log.scrollTop = log.scrollHeight;
}

function appendNode(node, force) {
  const stick = force || nearBottom();
  log.append(node);
  if (stick) log.scrollTop = log.scrollHeight;
  $("empty").hidden = true;
  if (state.conversation) {
    $("rename-chat").hidden = false;
    $("delete-chat").hidden = false;
  }
}

function stateBadge(runState, label) {
  const badge = el("span", label || STATE_LABEL[runState] || "状态待查", "badge");
  badge.dataset.state = runState;
  badge.className = "badge state-" + runState;
  return badge;
}

function appendParagraphs(parent, text) {
  const message = text || "本轮没有可显示的文本。";
  if (!/^(?:#{1,6}\s|[-*]\s|\d+[.]\s|```)|\*\*|`[^\n`]+`|\[[^\]]+\]\(https?:/m.test(message)) {
    parent.append(el("p", message));
    return;
  }
  const inline = (node, line) => {
    const tokens = /\*\*([^*\n]+)\*\*|`([^`\n]+)`|\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)/g;
    let offset = 0;
    for (const token of line.matchAll(tokens)) {
      node.append(line.slice(offset, token.index));
      if (token[1]) node.append(el("strong", token[1]));
      else if (token[2]) node.append(el("code", token[2]));
      else {
        const link = el("a", token[3]);
        link.href = token[4];
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        node.append(link);
      }
      offset = token.index + token[0].length;
    }
    node.append(line.slice(offset));
  };
  let list = null;
  let code = null;
  for (const line of message.split(/\r?\n/)) {
    if (/^```/.test(line)) {
      list = null;
      if (code) code = null;
      else {
        code = el("code");
        const pre = el("pre");
        pre.append(code);
        parent.append(pre);
      }
      continue;
    }
    if (code) { code.append(line + "\n"); continue; }
    const item = /^\s*([-*]|\d+[.])\s+(.+)$/.exec(line);
    if (item) {
      const tag = /^\d/.test(item[1]) ? "ol" : "ul";
      if (list?.localName !== tag) { list = el(tag); parent.append(list); }
      const li = el("li");
      inline(li, item[2]);
      list.append(li);
      continue;
    }
    list = null;
    if (!line.trim()) continue;
    const heading = /^(#{1,6})\s+(.+)$/.exec(line);
    const node = el(heading ? "h" + Math.min(6, heading[1].length + 2) : "p");
    inline(node, heading ? heading[2] : line);
    parent.append(node);
  }
}

function section(title, items) {
  const wrap = el("div", null, "msg-section");
  wrap.append(el("h3", title));
  const list = el("ul");
  for (const item of items) list.append(el("li", item));
  wrap.append(list);
  return wrap;
}

function userNode(text) {
  const item = el("article", null, "msg user");
  item.append(el("p", text));
  return item;
}

function choiceIsCurrent(runId, candidateId) {
  const waiting = state.waitingChoice;
  return Number.isSafeInteger(state.choiceVersion) && waiting?.run_id === runId &&
    Date.parse(waiting?.expires_at) > Date.now() && waiting.options?.some(option => option.id === candidateId);
}

function candidateOptions(article, options, owner) {
  const list = el("ol", null, "candidate-options candidate-card");
  const runId = article.dataset.runId;
  for (const [index, option] of (options || []).entries()) {
    const role = { pickup: "上车点", dropoff: "下车点" }[option.role];
    const qualifier = [role, option.region, option.county].filter(Boolean).join(" · ");
    const label = option.label + (qualifier ? "（" + qualifier + "）" : "");
    const item = el("li");
    const control = button((index + 1) + "）" + label, () => {
      if (!article.isConnected || currentConversationId() !== owner ||
          state.running || !choiceIsCurrent(runId, option.id)) return;
      const selection = "选择" + option.label + (option.region ? "（" + option.region + "）" : "");
      return submit(selection, crypto.randomUUID(), {
        append: true, reasoningEffort: $("reasoning-effort").value, expectedVersion: state.choiceVersion,
        choiceAction: { run_id: runId, candidate_id: option.id }, tripRef: null,
      });
    });
    control.dataset.candidateId = option.id;
    control.disabled = true;
    item.append(control);
    list.append(item);
  }
  return list;
}

const TOOL_LABEL = {
  search_guizhou_knowledge: "检索本地知识库",
  weather_forecast: "查询天气",
  route: "查询地图路线",
  route_matrix: "查询路线距离",
  search_places: "查找地图地点",
  resolve_guizhou_place: "核对贵州地点",
  map_route: "查询地图路线",
  read_skill: "阅读旅行规程",
  search_travel_sources: "补查网络资料",
  web_search: "补查网络资料",
  web_fetch: "读取网页原文",
  verify_travel_notice: "核验公告",
  read_observation: "读取查询回执",
  search_trains: "查询铁路车次",
  rail_search: "查询铁路车次",
  "get-tickets": "查询铁路车次",
  "get-station-code-by-names": "核对铁路车站",
  flight_search: "查询航班",
  hotel_search: "查询酒店",
  search_flights: "查询航班",
  search_hotels: "查询酒店",
  preview_itinerary_draft: "校验行程草案",
  preview_saved_trip_edit: "预览行程修改",
};

const TOOL_STATUS = {
  running: "进行中", pass: "已完成", ok: "已完成", completed: "已完成",
  partial: "部分成功", no_evidence: "无有效资料", no_results: "无有效资料",
  needs_input: "待补充条件", timeout: "已超时", unavailable: "暂不可用",
  fail: "失败", failed: "失败", error: "失败",
  cancelled: "已取消", interrupted: "已中断", skipped: "未执行",
  reused: "已复用", returned: "已返回，待核对",
};

function createToolActivity() {
  const panel = el("details", null, "tool-activity");
  const title = el("summary", "工具进度");
  const list = el("ul");
  panel.dataset.toolActivity = "";
  panel.append(title, list);
  const activity = { panel, title, list, calls: new Map(), lastOpen: false, userOpen: undefined };
  panel.addEventListener("toggle", () => {
    if (panel.open !== activity.lastOpen) activity.userOpen = panel.open;
    activity.lastOpen = panel.open;
  });
  return activity;
}

function setActivityOpen(activity, defaultOpen) {
  // Preserve a visitor's choice even if the native toggle event is still queued.
  if (activity.panel.open !== activity.lastOpen) activity.userOpen = activity.panel.open;
  activity.lastOpen = activity.userOpen ?? defaultOpen;
  activity.panel.open = activity.lastOpen;
}

function updateToolActivity(activity, data, running) {
  const id = data.call_id || data.id;
  if (typeof id !== "string" || !id) return;
  const previous = activity.calls.get(id);
  const name = data.name || data.tool || previous?.name;
  const status = running ? "running" : typeof data.status === "string" ? data.status.toLowerCase() : "unknown";
  if (!name || (running && previous) || (status === "skipped" && !previous)) return;
  const row = previous?.row || el("li");
  row.dataset.toolCallId = id;
  const label = Object.hasOwn(TOOL_LABEL, name) ? TOOL_LABEL[name] : "执行旅行工具";
  const statusLabel = Object.hasOwn(TOOL_STATUS, status) ? TOOL_STATUS[status] : "状态待查";
  const elapsed = Number.isFinite(data.elapsed_ms) && data.elapsed_ms >= 0 ? data.elapsed_ms + " ms" : previous?.elapsed;
  const summary = typeof data.summary === "string" ? data.summary : previous?.summary;
  const warning = typeof data.error_message === "string" ? data.error_message : previous?.warning;
  const reused = data.cache_reused ?? previous?.reused;
  row.replaceChildren(el("span", [label, statusLabel, elapsed, reused === true && status !== "reused" ? "已复用" : ""]
    .filter(Boolean).join(" · ")));
  if (summary) row.append(el("p", summary, "hint"));
  if (warning) row.append(el("p", warning, "hint"));
  if (!previous) activity.list.append(row);
  activity.calls.set(id, { row, name, status, elapsed, summary, warning, reused });
  activity.title.textContent = "工具进度（" + activity.calls.size + "）";
}

function completedToolActivity(run, liveActivity) {
  const activity = liveActivity || createToolActivity();
  const tools = run?.result?.tool_activity;
  if (Array.isArray(tools)) {
    for (const tool of tools) {
      if (tool && typeof tool === "object") updateToolActivity(activity, tool, false);
    }
  }
  for (const [id, call] of activity.calls) {
    if (call.status === "running") {
      const status = ["failed", "cancelled", "interrupted"].includes(run?.state) ? run.state : "unknown";
      updateToolActivity(activity, { call_id: id, status }, false);
    }
  }
  if (!activity.calls.size) return null;
  setActivityOpen(activity, false);
  return activity.panel;
}

function assistantNode({ text, run, runState, liveActivity }) {
  const article = el("article", null, "msg assistant");
  if (run && run.run_id) article.dataset.runId = run.run_id;
  const head = el("div", null, "msg-head");
  const body = el("div", null, "msg-body");
  const typed = run && run.result && run.result.result;
  const queryLabel = { completed: "查询成功", partial: "部分成功", failed: "查询失败" }[typed?.query_status];
  const submission = typed?.kind === "task_submission";
  const sourceSuggestion = typed?.kind !== "task_suggestion" && (typed?.suggestion_id || run?.suggestion_id);
  if (sourceSuggestion) {
    state.suggestionOutcomes.set(sourceSuggestion, typed?.submission_status || typed?.query_status ||
      (runState === "interrupted" ? "failed" : runState));
  }
  head.append(stateBadge(queryLabel ? typed.query_status : runState, submission ? "条件已保存" : queryLabel),
    el("span", "助手", "hint"));
  appendParagraphs(body, text);
  article.append(head);
  if (liveActivity || Array.isArray(run?.result?.tool_activity)) {
    const activity = completedToolActivity(run, liveActivity);
    if (activity) article.append(activity);
  }
  article.append(body);
  const first = typed?.kind === "task_suggestion" ? typed : typed?.task_suggestion;
  const additional = Array.isArray(typed?.task_suggestions) ? typed.task_suggestions : [];
  const seen = new Set();
  const owner = currentConversationId();
  if (Array.isArray(typed?.map_search?.places) && typed.map_search.places.length) {
    const places = el("ul", null, "chat-map-places");
    for (const place of typed.map_search.places) {
      const row = el("li");
      row.append(el("strong", place.label), el("small", place.address, "map-address"));
      places.append(row);
    }
    const open = button("在地图上选点", async () => {
      const {openTask} = await import("./tasks/task-home.js");
      if (article.isConnected && currentConversationId() === owner) {
        await openTask("map", open, null, typed.map_search);
      }
    });
    open.dataset.mapSearchOpen = "";
    article.append(places, open);
  }
  for (const suggestion of [first, ...additional]) {
    if (suggestion?.kind !== "task_suggestion" || seen.has(suggestion.task_type) || !globalThis.travelTaskSuggestion) continue;
    const card = window.travelTaskSuggestion(suggestion, () => suggestionVersion(article, suggestion, owner), owner, run.run_id);
    if (card) {
      seen.add(suggestion.task_type);
      const status = state.suggestionStates[suggestion.suggestion_id];
      if (status) card.updateTaskStatus(status);
      if (typed === suggestion && text.trim() === suggestion.reason) body.remove();
      article.append(card);
    }
  }
  if (typed?.kind === "structured_task" && Array.isArray(typed.cards)) {
    for (const card of typed.cards) article.append(taskResultCard(card, typed));
  }
  if (typed?.kind === "candidate_choices") {
    article.append(candidateOptions(article, typed.options, owner), el("p", "正在核对候选状态。", "candidate-prompt"));
  }
  if (typed?.kind === "trip_exports") {
    for (const item of typed.exports || []) {
      article.append(el("p", `${item.format.toUpperCase()} · ${item.action}`, "hint"));
      article.append(...exportLinksFor(item.artifact_id));
    }
  }
  const itinerary = typed?.kind === "itinerary" ? typed : typed?.itinerary_draft;
  if (itinerary?.kind === "itinerary" && itinerary.timeline) {
    article.append(itineraryBlock(itinerary, { saved: false }));
  }
  if (typed && ["patch_preview", "recheck"].includes(typed.kind)) {
    const card = safeRenderCard(typed.card);
    if (card) article.append(card);
    if (card && typed.kind === "patch_preview" && typed.rule_status !== "conflict") {
      article.append(patchControls(typed));
    }
  }
  // v2 history may carry visitor-facing qualifications only in this optional list.
  const concise = value => value.replace(/[\s。，；：]+/g, "");
  const bodyText = concise(text);
  const notes = [...new Set(run?.result?.uncertainties || [])].filter(note =>
    typeof note === "string" && /[\u3400-\u9fff]/.test(note) &&
    !/[a-z]+_[a-z]|businessData|\b(?:PASS|FAIL|BLOCKED|SKIPPED|timeout)\b/i.test(note) &&
    !bodyText.includes(concise(note)));
  if (notes.length) article.append(section("待核实", notes));
  const actions = el("div", null, "msg-actions");
  actions.append(button("复制", () => copyText(text, actions.firstChild)));
  if (run && run.run_id && runState !== "running" && !submission && run.can_regenerate !== false) {
    actions.append(button("重新生成", () => regenerate(run.run_id)));
  }
  article.append(actions);
  return article;
}

function taskResultCard(card, result) {
  const panel = el("section", null, "task-result-card");
  panel.append(el("h3", card.title));
  const facts = el("dl");
  for (const { label, value } of card.fields) {
    facts.append(el("dt", label), el("dd", value));
  }
  panel.append(facts);
  if (card.map_route) window.travelRouteMap?.(panel, card.map_route);

  const actions = el("div", null, "task-card-actions");
  const target = card.candidate_id && result.query_id
    ? { query_id: result.query_id, candidate_id: card.candidate_id } : null;
  const expired = () => target && Date.parse(result.expires_at) <= Date.now();
  const act = (action, text) => {
    if (state.running) { setStatus("请先等待当前查询结束，或停止查询。"); return; }
    if (action !== "requery" && expired()) { refreshChoicePrompts(); return; }
    return submit(text, crypto.randomUUID(), { append: true, resultAction: { ...target, action } });
  };
  if (target) {
    const select = button("选择这项", () => act("select", "选择" + card.title));
    select.dataset.queryId = result.query_id;
    select.dataset.resultId = card.candidate_id;
    select.dataset.needsCurrentResult = "";
    markSelected(select);
    actions.append(select);
  }
  const ask = button("继续询问此结果", () => {
    if (expired()) { refreshChoicePrompts(); return; }
    const input = $("input");
    const prefix = "关于刚才查询的" + (target ? card.title : card.reference || card.title) + "，";
    const id = currentConversationId();
    const previous = cardDrafts.get(id);
    const draft = previous && input.value.startsWith(previous.prefix)
      ? input.value.slice(previous.prefix.length) : input.value;
    if (prefix.length + draft.length > input.maxLength) {
      setStatus("聊天草稿已满，请先缩短内容。"); return;
    }
    cardDrafts.set(id, { prefix, target });
    input.value = prefix + draft;
    input.focus();
    input.setSelectionRange(input.value.length, input.value.length);
  });
  if (target) ask.dataset.needsCurrentResult = "";
  actions.append(ask);
  if (target) actions.append(button("重新查询", () => act("requery", "按原条件重新查询" + card.title)));
  actions.append(button("返回任务入口", () => {
    const menu = document.querySelector(".task-switcher");
    menu.open = true;
    menu.querySelector("button").focus();
  }));
  panel.append(actions);
  if (target && result.expires_at) {
    panel.dataset.resultExpiry = result.expires_at;
    const expiry = el("p", "这组结果已过期，可以按原条件重新查询。", "hint");
    expiry.classList.add("result-expired");
    expiry.hidden = !expired();
    panel.append(expiry);
    for (const control of actions.querySelectorAll("[data-needs-current-result]")) control.disabled = expired();
  }
  return panel;
}

function markSelected(control) {
  const choice = state.selectedCandidate;
  const selected = choice?.candidate_id === control.dataset.resultId && choice?.query_id === control.dataset.queryId;
  control.setAttribute("aria-pressed", String(selected));
  control.textContent = selected ? "已选择" : "选择这项";
}

function assistantPlaceholder(label) {
  const article = el("article", null, "msg assistant");
  article.dataset.placeholder = "true";
  const head = el("div", null, "msg-head");
  head.append(stateBadge("running", label || "查询中"));
  const hint = el("p", "正在查询，结果会显示在这里。", "hint");
  const candidate = el("div", null, "msg-body");
  candidate.dataset.answerCandidate = "";
  candidate.hidden = true;
  article.append(head, hint, candidate);
  streamViews.set(article, { hint, candidate, answerId: null, activity: null });
  return article;
}

const localTime = (value) => value ? String(value).slice(11, 16) : "";

function safeRenderCard(packet, actions) {
  if (!state.schema || typeof renderResult !== "function" || !packet) return null;
  try {
    const card = renderResult(packet, state.schema, { ...actions, visitor: true });
    return card && card.dataset && card.dataset.error === "true" ? null : card;
  } catch (error) {
    return null;
  }
}

function patchControls(typed) {
  const conversationId = state.conversation?.id;
  const controls = el("div", null, "msg-actions");
  controls.dataset.proposalId = typed.proposal_id;
  const status = el("span", null, "hint");
  status.setAttribute("role", "status");
  const key = crypto.randomUUID();
  const apply = async (action) => {
    if (state.running) { status.textContent = "请等当前聊天结束。"; return; }
    if (!conversationId || state.conversation?.id !== conversationId) return;
    for (const item of controls.querySelectorAll("button")) item.disabled = true;
    const path = `/trips/${encodeURIComponent(typed.trip_id)}/patch`;
    const body = { proposal_id: typed.proposal_id, base_revision: typed.base_revision,
      conversation_id: conversationId };
    if (action === "commit") Object.assign(body, { confirmed: true, idempotency_key: key });
    try {
      const receipt = await api(path + "/" + action, { method: "POST", body });
      finishPatchControls(typed.proposal_id, receipt.save_status);
      if (receipt.save_status === "saved") await refreshPatchedTrip(typed.trip_id);
    } catch (error) {
      status.textContent = error.message;
      if (error.status !== 409 && error.status !== 410) {
        for (const item of controls.querySelectorAll("button")) item.disabled = false;
      }
    }
  };
  controls.append(button("确认这次修改", () => apply("commit")),
    button("取消这次修改", () => apply("discard")), status);
  return controls;
}

function finishPatchControls(proposalId, saveStatus) {
  for (const controls of log.querySelectorAll("[data-proposal-id]")) {
    if (controls.dataset.proposalId !== proposalId) continue;
    controls.replaceChildren(el("span", saveStatus === "saved" ? "修改已保存" : "修改已取消", "hint"));
  }
}

async function refreshPatchedTrip(tripId) {
  if (state.openTrip?.trip_id === tripId) await openSavedTrip(tripId);
  await loadTrips();
}

function exportLinksFor(artifactId) {
  if (!/^[0-9a-f]{32}$/.test(String(artifactId || ""))) return [];
  const base = `/api/v2/exports/${artifactId}`;
  const wrap = el("div", null, "result-actions");
  const view = el("a", "打开预览");
  view.href = base;
  view.target = "_blank";
  view.rel = "noopener noreferrer";
  const download = el("a", "下载文件");
  download.href = base + "?download=1";
  download.setAttribute("download", "");
  wrap.append(view, download);
  return [wrap];
}

function coordinateList(result) {
  const points = result && Array.isArray(result.map_points) ? result.map_points : [];
  const usable = points.filter((point) => typeof point.latitude === "number"
    && typeof point.longitude === "number");
  if (!usable.length) return null;
  const details = el("details", null, "coordinate-list");
  details.append(el("summary", "站点坐标与地图链接"));
  const list = el("ul");
  for (const point of usable) {
    const item = el("li", `${point.label || "行程站点"} · WGS84 `
      + `${point.latitude.toFixed(6)}, ${point.longitude.toFixed(6)} `);
    const link = el("a", "在 OpenStreetMap 查看");
    link.href = `https://www.openstreetmap.org/?mlat=${point.latitude}&mlon=${point.longitude}`
      + `#map=17/${point.latitude}/${point.longitude}`;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    item.append(link);
    list.append(item);
  }
  details.append(list);
  return details;
}

function itineraryBlock(typed, { saved = false, trip = null, withExports = true } = {}) {
  const wrap = el("div", null, "itinerary-block");
  if (typed.draft_id) wrap.dataset.draftId = typed.draft_id;
  if (trip && trip.trip_id) wrap.dataset.tripId = trip.trip_id;
  const card = safeRenderCard(typed.timeline, { saved, export: (result) => exportLinksFor(result.artifact_id) });
  if (card) {
    wrap.append(card);
  } else {
    const fallback = el("article", null, "result");
    fallback.append(el("p", "结构化行程暂无法展示，文字说明仍保留。", "hint"));
    wrap.append(fallback);
  }
  const coordinates = coordinateList(typed.timeline && typed.timeline.result);
  if (coordinates) wrap.append(coordinates);
  if (saved && trip) {
    if (withExports) wrap.append(exportBar(trip.trip_id, trip.revision));
  } else {
    wrap.append(draftControls(typed, wrap));
  }
  return wrap;
}

function draftControls(typed, wrap) {
  const result = (typed.timeline && typed.timeline.result) || {};
  const tools = el("div", null, "draft-tools");
  const conflict = result.feasibility === "conflict";
  tools.append(el("p", conflict
    ? "这份草稿有冲突，暂不能保存。"
    : "草稿状态：待核实。确认保存后会生成正式行程版本。", conflict ? "status warn" : "hint"));
  if (conflict) {
    const failures = ((result.validation_report && result.validation_report.rule_results) || [])
      .filter((row) => row.status === "fail")
      .map((row) => row.message || "行程安排存在冲突");
    if (failures.length) tools.append(section("冲突项", failures));
  }
  const actions = el("div", null, "trip-actions");
  const save = button("确认并保存行程", () => saveDraft(typed, wrap, save), "primary");
  save.disabled = conflict;
  actions.append(save);
  tools.append(actions);

  const stops = (result.days || []).flatMap((day) => (day.stops || [])
    .filter((stop) => !stop.completed && !stop.locked
      && ((stop.arrival_local && stop.departure_local) || (stop.suggested_start_local && stop.suggested_end_local)))
    .map((stop) => ({ day, stop })));
  if (stops.length) {
    const editor = el("details", null, "draft-editor");
    editor.append(el("summary", "修改站点时间（保存前重新校验）"));
    for (const row of stops) {
      const form = el("form", null, "stop-edit");
      form.append(el("span", `${row.day.date} · ${row.stop.label}`, "stop-label"));
      const arrival = document.createElement("input");
      arrival.type = "time";
      arrival.required = true;
      arrival.value = localTime(row.stop.arrival_local || row.stop.suggested_start_local);
      arrival.setAttribute("aria-label", `${row.stop.label} ${row.stop.arrival_local ? "到达时间" : "建议开始时间"}`);
      const departure = document.createElement("input");
      departure.type = "time";
      departure.required = true;
      departure.value = localTime(row.stop.departure_local || row.stop.suggested_end_local);
      departure.setAttribute("aria-label", `${row.stop.label} ${row.stop.departure_local ? "离开时间" : "建议结束时间"}`);
      const submit = el("button", "保存时间");
      submit.type = "submit";
      form.append(arrival, departure, submit);
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        submit.disabled = true;
        editStop(typed.draft_id, row.stop.stop_id, arrival.value, departure.value, wrap)
          .catch(reportError)
          .finally(() => { submit.disabled = false; });
      });
      editor.append(form);
    }
    tools.append(editor);
  }
  return tools;
}

async function editStop(draftId, stopId, arrival, departure, wrap) {
  const draft = await api(`/drafts/${encodeURIComponent(draftId)}/edit`, {
    method: "POST",
    body: { stop_id: stopId, arrival, departure },
  });
  if (!draft.timeline) throw new Error("修改后的草稿缺少时间轴。");
  const next = itineraryBlock({ kind: "itinerary", draft_id: draft.draft_id, timeline: draft.timeline });
  wrap.replaceWith(next);
  setStatus("草稿已重新校验，请确认保存。");
}

async function saveDraft(typed, wrap, control) {
  control.disabled = true;
  try {
    const draft = await api(`/drafts/${encodeURIComponent(typed.draft_id)}`);
    if (!draft.timeline) throw new Error("草稿已失效，请重新生成行程。");
    if (draft.timeline.result.feasibility === "conflict") {
      setStatus("行程有冲突，请先调整时间再保存。");
      return;
    }
    const version = await api("/trips", {
      method: "POST",
      body: {
        confirmed: true,
        draft_id: draft.draft_id,
        draft_version: draft.draft_version,
        confirmation_token: draft.confirmation_token,
        accepted_unknowns: draft.unknowns || [],
        idempotency_key: crypto.randomUUID(),
      },
    });
    const note = el("div", null, "saved-note");
    note.append(stateBadge("completed", `已保存 r${version.revision}`),
      el("span", "行程已在下方打开，可在行程页导出。", "hint"));
    wrap.replaceWith(note);
    await loadTrips();
    await openSavedTrip(version.trip_id);
    setStatus(`已保存行程 r${version.revision}。`);
  } catch (error) {
    if (error.status === 409) setStatus("保存被拒绝：" + error.message);
    else setStatus("保存失败：" + error.message);
    if (error.status === 401) showAuth("登录已过期，请重新登录。");
  } finally {
    control.disabled = false;
  }
}

function tripLabel(trip) {
  const destination = trip.destination || "贵州";
  return trip.start_date ? `${destination} · ${trip.start_date}` : destination;
}

function renderTrips() {
  const list = $("trips");
  list.replaceChildren();
  if (!state.trips.length) {
    list.append(el("li", "暂无已保存行程", "hint"));
    return;
  }
  for (const trip of state.trips) {
    const row = el("li");
    const select = el("button", null, "trip-select");
    select.type = "button";
    select.append(el("span", tripLabel(trip), "trip-title"),
      el("span", `r${trip.revision} · ${trip.days} 天 · ${trip.pending_count} 项待核实`, "trip-meta"));
    select.addEventListener("click", () => openSavedTrip(trip.trip_id).catch(reportError));
    row.append(select);
    list.append(row);
  }
}

async function loadTrips() {
  const data = await api("/trips?limit=50");
  state.trips = data.items || [];
  renderTrips();
}

async function openSavedTrip(tripId, { expectedRevision, bind = true } = {}) {
  const ownerConversation = currentConversationId();
  const version = await api(`/trips/${encodeURIComponent(tripId)}`);
  if (ownerConversation !== currentConversationId() || $("app").hidden) return;
  if (expectedRevision !== undefined && version.revision !== expectedRevision) {
    throw new Error("行程版本已变化，请返回会话刷新后再打开。");
  }
  state.openTrip = version;
  state.pendingTripRef = bind ? { trip_id: version.trip_id, revision: version.revision } : null;
  renderTripView(version, { showBind: !bind });
  $("app").classList.remove("sidebar-open");
  $("toggle-sidebar").setAttribute("aria-expanded", "false");
}

function renderTripView(version, { showBind = false } = {}) {
  const view = $("trip-view");
  view.hidden = false;
  view.replaceChildren();
  const head = el("div", null, "trip-view-head");
  head.append(el("h2", `已保存行程 r${version.revision}`));
  if (showBind) head.append(button("继续讨论此行程", () => {
    state.pendingTripRef = { trip_id: version.trip_id, revision: version.revision };
    renderTripView(version);
    $("input").focus();
  }));
  head.append(button("收起", () => {
    view.hidden = true;
    view.replaceChildren();
    state.openTrip = null;
    state.pendingTripRef = null;
  }));
  view.append(head);
  view.append(exportBar(version.trip_id, version.revision));
  view.append(itineraryBlock({ kind: "itinerary", timeline: version.timeline },
    { saved: true, trip: version, withExports: false }));
}

function exportBar(tripId, revision) {
  const wrap = el("div", null, "trip-export");
  const actions = el("div", null, "trip-actions");
  const panel = el("div", null, "export-panel");
  actions.append(
    button("导出 HTML", () => exportTrip(tripId, revision, "html", panel)),
    button("导出 PDF", () => exportTrip(tripId, revision, "pdf", panel)),
  );
  wrap.append(actions, panel);
  return wrap;
}

async function exportTrip(tripId, revision, format, panel) {
  setStatus("正在生成路书…");
  try {
    const data = await api(`/trips/${encodeURIComponent(tripId)}/exports`, {
      method: "POST",
      body: { revision, format },
    });
    panel.replaceChildren();
    const card = safeRenderCard({ result: data.result, evidence: [] },
      { export: (result) => exportLinksFor(result.artifact_id) });
    if (card) {
      panel.append(card);
    } else {
      const fallback = el("article", null, "result");
      fallback.append(el("p", data.result.action));
      fallback.append(...exportLinksFor(data.result.artifact_id));
      panel.append(fallback);
    }
    setStatus(data.result.status === "fallback_available"
      ? "PDF 生成失败，已提供同版本 HTML。" : "路书已生成。");
  } catch (error) {
    setStatus("导出失败：" + error.message);
    if (error.status === 401) showAuth("登录已过期，请重新登录。");
  }
}


function renderConversations() {
  const list = $("conversations");
  list.replaceChildren();
  for (const item of state.conversations) {
    const row = el("li");
    row.dataset.conversationId = item.id;
    row.dataset.current = String(state.conversation && state.conversation.id === item.id);
    const select = el("button", null, "conv-select");
    select.type = "button";
    select.setAttribute("aria-current", state.conversation && state.conversation.id === item.id ? "true" : "false");
    select.append(el("span", item.title, "conv-title"), el("span", "创建于 " + timeLabel(item.created_at), "conv-time"));
    select.addEventListener("click", () => selectConversation(item.id).catch(reportError));
    const actions = el("span", null, "conv-actions");
    const rename = button("改名", () => startRename(item));
    rename.setAttribute("aria-label", "重命名会话 " + item.title);
    const remove = button("删除", () => deleteConversation(item), "danger");
    remove.setAttribute("aria-label", "删除会话 " + item.title);
    actions.append(rename, remove);
    row.append(select, actions);
    list.append(row);
  }
}

async function loadConversations() {
  const data = await api("/conversations?limit=50");
  state.conversations = data.items || [];
  renderConversations();
}

async function enterApp() {
  const navigationKey = "travel.map.workspace";
  let savedNavigation, navigation;
  try {
    savedNavigation = sessionStorage.getItem(navigationKey);
    const saved = JSON.parse(savedNavigation);
    if (saved?.owner && JSON.parse(saved.scope)[0] === state.me.id) navigation = saved;
  } catch { /* Optional navigation state. */ }
  $("auth").hidden = true;
  $("app").hidden = false;
  $("fatal").hidden = true;
  $("account").textContent = "账号：" + (state.me.username || "");
  state.schema = await api("/ui/reply-schema").catch(() => null);
  await loadConversations();
  await loadTrips().catch(() => { state.trips = []; renderTrips(); });
  const link = new URLSearchParams(location.search);
  const linkedChat = link.get("conversation");
  if (linkedChat && !state.conversations.some(item => item.id === linkedChat)) {
    try {
      state.conversations.push(await api("/conversations/" + encodeURIComponent(linkedChat)));
      renderConversations();
    } catch (error) {
      showEmpty();
      reportError(error);
      return;
    }
  }
  const remembered = linkedChat || navigation?.owner || localStorage.getItem("travel.conversation");
  const target = state.conversations.find((item) => item.id === remembered) || state.conversations[0];
  if (target) await selectConversation(target.id);
  else showEmpty();
  if (link.get("trip")) {
    const expectedRevision = Number(link.get("revision"));
    if (Number.isSafeInteger(expectedRevision) && expectedRevision > 0) {
      await openSavedTrip(link.get("trip"), { expectedRevision, bind: false }).catch(reportError);
    }
  }
  const tool = link.get("tool");
  if (["rail", "flight", "hotel", "map", "itinerary"].includes(tool)) {
    const { openTask } = await import("./tasks/task-home.js");
    await openTask(tool, $("input"));
  }
  try {
    if (!savedNavigation || savedNavigation !== sessionStorage.getItem(navigationKey)) return;
    sessionStorage.removeItem(navigationKey);
    if (linkedChat || link.has("trip") || link.has("tool")) return;
    if (navigation?.owner === currentConversationId()) {
      $("input").value = navigation.composer || "";
      state.pendingTripRef = navigation.tripRef || null;
      const owners = new Set(state.conversations.map(item => item.id));
      for (const [id, text] of navigation.composerDrafts || []) {
        if (owners.has(id) && typeof text === "string") composerDrafts.set(id, text);
      }
      if (Number.isSafeInteger(navigation.conditionVersion) && navigation.conditions?.length) {
        const fields = $("trip-conditions-fields").elements;
        for (const [name, value] of navigation.conditions) {
          const field = fields.namedItem(name);
          if (!field) continue;
          field.value = value;
          state.formDirty.add(name);
        }
        if (state.formDirty.size) state.formVersion = navigation.conditionVersion;
      }
      for (const [id, value] of [["manual-skill", navigation.skill], ["reasoning-effort", navigation.reasoning]]) {
        const select = $(id);
        if ([...select.options].some(option => option.value === value)) select.value = value;
      }
      $("manual-skill").dispatchEvent(new Event("change"));
      $("reasoning-effort").dispatchEvent(new Event("change"));
      updateComposer();
    }
  } catch { /* Chat works without a saved workbench navigation. */ }
}

function showEmpty() {
  $("empty").hidden = false;
  $("conversation-title").textContent = state.conversation?.title || "旅行工作台";
  $("conversation-meta").textContent = "";
  $("rename-chat").hidden = true;
  $("delete-chat").hidden = true;
  updateComposer();
}

async function selectConversation(id) {
  const conversation = state.conversations.find((item) => item.id === id);
  if (!conversation) { showEmpty(); return; }
  closeStream();
  state.running = false;
  state.stopping = false;
  state.activeRun = null;
  state.placeholder = null;
  updateComposer();
  const previous = currentConversationId();
  if (previous && previous !== id) {
    state.pendingTripRef = null;
    state.openTrip = null;
    $("trip-view").hidden = true;
    $("trip-view").replaceChildren();
    if ($("input").value) composerDrafts.set(previous, $("input").value);
    else composerDrafts.delete(previous);
    $("input").value = composerDrafts.get(id) || "";
  }
  state.conversation = conversation;
  state.taskContextId = null;
  state.suggestionStates = {};
  state.suggestionOutcomes.clear();
  state.taskTripRef = null;
  state.selectedCandidate = null;
  state.waitingChoice = null;
  state.choiceVersion = null;
  clearTimeout(state.choiceExpiryTimer);
  localStorage.setItem("travel.conversation", id);
  $("conversation-title").textContent = conversation.title;
  $("conversation-meta").textContent = "创建于 " + timeLabel(conversation.created_at);
  $("rename-chat").hidden = false;
  $("delete-chat").hidden = false;
  $("app").classList.remove("sidebar-open");
  $("toggle-sidebar").setAttribute("aria-expanded", "false");
  $("empty").hidden = true;
  renderConversations();
  log.replaceChildren();
  setStatus("");
  $("retry-slot").replaceChildren();
  state.formVersion = null;
  state.formDirty.clear();
  state.formSlots = {};
  $("trip-conditions-fields").disabled = true;
  for (const field of $("trip-conditions-fields").elements) field.value = "";
  $("trip-conditions-status").textContent = "";
  const [messages, runs] = await Promise.all([
    api(`/conversations/${id}/messages?limit=100`),
    api(`/conversations/${id}/runs?limit=50`),
    refreshConditions(id),
  ]);
  if (state.conversation?.id !== id) return;
  const historyRuns = runs.items || [];
  const latest = historyRuns[0];
  if (latest?.state === "running") {
    const snapshot = await api("/runs/" + encodeURIComponent(latest.run_id)).catch(error => {
      if (state.conversation?.id === id) throw error;
    });
    if (state.conversation?.id !== id) return;
    if (snapshot?.run_id !== latest.run_id) throw new Error("查询状态暂不可读取。");
    historyRuns[0] = { ...latest, ...snapshot };
  }
  renderHistory(messages.items || [], historyRuns);
  syncSuggestionStates({ suggestion_states: state.suggestionStates });
  refreshChoicePrompts();
  if (log.children.length) $("empty").hidden = true;
  else showEmpty();
  scrollToBottom(true);
  if (log.children.length && matchMedia("(pointer: fine)").matches) $("input").focus({ preventScroll: true });
}

function renderHistory(messages, runs) {
  for (const run of runs.slice().reverse()) {
    if (run.suggestion_id) state.suggestionOutcomes.set(run.suggestion_id,
      run.result?.result?.submission_status || run.result?.result?.query_status ||
      (run.state === "interrupted" ? "failed" : run.state));
  }
  const answered = runs.slice().reverse().filter((run) => run.result && run.result.assistant_text);
  let index = 0;
  for (const message of messages) {
    if (message.role === "user") {
      log.append(userNode(message.content));
      continue;
    }
    const run = answered[index++] || null;
    log.append(assistantNode({
      text: run && run.result ? run.result.assistant_text : message.content,
      run,
      runState: run ? run.state : "completed",
    }));
  }
  // A run may finish between the parallel messages and runs requests; render
  // any answered run that has no message row in the fetched page yet.
  for (; index < answered.length; index++) {
    const run = answered[index];
    log.append(assistantNode({
      text: run.result.assistant_text,
      run,
      runState: run.state,
    }));
  }
  const latest = runs[0];
  if (latest && latest.state === "running") {
    const placeholder = assistantPlaceholder();
    placeholder.dataset.runId = latest.run_id;
    log.append(placeholder);
    state.running = true;
    updateComposer();
    setStatus("正在恢复上一轮查询…");
    connect(latest.run_id, 0, placeholder);
  } else if (latest && latest.state === "interrupted") {
    log.append(assistantNode({
      text: "上一轮查询因本地服务重启而中断。可以重新生成，或直接继续提问。",
      run: latest,
      runState: "interrupted",
    }));
  }
}

function refreshChoicePrompts() {
  clearTimeout(state.choiceExpiryTimer);
  const waiting = state.waitingChoice;
  const remaining = Date.parse(waiting?.expires_at) - Date.now();
  let nextExpiry = remaining > 0 ? remaining : Infinity;
  if (!(remaining > 0)) state.waitingChoice = null;
  for (const panel of log.querySelectorAll("[data-result-expiry]")) {
    const left = Date.parse(panel.dataset.resultExpiry) - Date.now();
    const expired = left <= 0;
    panel.querySelector(".result-expired").hidden = !expired;
    for (const control of panel.querySelectorAll("[data-needs-current-result]")) control.disabled = expired;
    if (left > 0) nextExpiry = Math.min(nextExpiry, left);
  }
  if (Number.isFinite(nextExpiry)) state.choiceExpiryTimer = setTimeout(refreshChoicePrompts, Math.min(nextExpiry, 2147483647));
  for (const hint of log.querySelectorAll(".candidate-prompt")) {
    const card = hint.closest("[data-run-id]");
    let available = false;
    for (const control of card.querySelectorAll("button[data-candidate-id]")) {
      const current = choiceIsCurrent(card.dataset.runId, control.dataset.candidateId);
      control.disabled = !current || state.running;
      available ||= current;
    }
    hint.textContent = available ? "点击地点或回复序号。" : "这组候选已结束。";
  }
}

async function refreshConditions(id) {
  const snapshot = await api("/conversations/" + encodeURIComponent(id) + "/state");
  if (state.conversation?.id !== id) return;
  state.taskContextId = snapshot.trip_context_id ?? 1;
  state.taskTripRef = snapshot.trip_ref || null;
  state.selectedCandidate = snapshot.selected_query_candidate || null;
  syncSuggestionStates(snapshot);
  for (const control of log.querySelectorAll('button[data-result-id]')) markSelected(control);
  state.choiceVersion = snapshot.version;
  const waiting = snapshot.waiting_choice;
  state.waitingChoice = waiting?.status === "waiting" ? waiting : null;
  refreshChoicePrompts();
  if (!state.formDirty.size) {
    state.formVersion = snapshot.version;
    state.formSlots = snapshot.slots;
    for (const field of $("trip-conditions-fields").elements) {
      const value = state.formSlots[field.name]?.value;
      field.value = Array.isArray(value) ? value.join("、") : value ?? "";
    }
  }
  $("trip-conditions-status").textContent = snapshot.discarded_form_version != null
    ? "表单版本已过期，请核对已确认的条件后重新填写。" : "";
  updateComposer();
  return snapshot.version;
}

$("trip-conditions-fields").addEventListener("input", (event) => {
  const field = event.target;
  if (!field.name) return;
  const current = state.formSlots[field.name]?.value;
  if (field.value === (Array.isArray(current) ? current.join("、") : String(current ?? ""))) state.formDirty.delete(field.name);
  else state.formDirty.add(field.name);
});

function updateComposer() {
  $("trip-conditions-fields").disabled = state.running || state.formVersion === null;
  $("send").disabled = state.running;
  $("stop").hidden = !state.running;
  $("stop").disabled = state.stopping;
}

function closeStream() {
  clearTimeout(state.reconnectTimer);
  state.reconnectTimer = null;
  state.recovery = null;
  const source = state.source;
  state.source = null;
  source?.close();
}

function connect(runId, after, placeholder) {
  closeStream();
  state.activeRun = runId;
  state.lastSeq = after;
  state.placeholder = placeholder;
  const owner = state.me?.id;
  const conversation = currentConversationId();
  const source = new EventSource(`${API}/runs/${encodeURIComponent(runId)}/events?after_seq=${state.lastSeq}`);
  state.source = source;
  const current = () => state.source === source && state.activeRun === runId &&
    state.me?.id === owner && currentConversationId() === conversation;
  for (const type of EVENT_TYPES) {
    source.addEventListener(type, (event) => {
      if (current()) onEvent(runId, type, event);
    });
  }
  source.onopen = () => {
    if (current() && !state.stopping) setStatus("查询中，可停止。");
  };
  source.onerror = () => {
    if (current()) return recoverRun(runId);
  };
}

async function recoverRun(runId) {
  if (!state.running || state.activeRun !== runId || state.recovery) return;
  closeStream();
  const recovery = { owner: state.me?.id, conversation: currentConversationId() };
  state.recovery = recovery;
  const current = () => state.recovery === recovery && state.activeRun === runId &&
    state.me?.id === recovery.owner && currentConversationId() === recovery.conversation;
  if (!state.stopping) setStatus("连接中断，正在核对上一轮状态…");
  try {
    const snapshot = await api("/runs/" + encodeURIComponent(runId));
    if (!current()) return;
    if (snapshot?.run_id !== runId) throw new Error("查询状态暂不可读取。");
    if (snapshot.state === "running") {
      connect(runId, state.lastSeq, state.placeholder);
    } else if (TERMINAL.has("run." + snapshot.state)) {
      finishRun(runId, snapshot.state, snapshot.result, snapshot.can_regenerate);
    } else {
      throw new Error("查询状态暂不可读取。");
    }
  } catch (error) {
    if (!current()) return;
    if (error.status === 401) {
      reportError(error);
    } else if ([403, 404, 410].includes(error.status)) {
      closeStream();
      state.placeholder?.remove();
      state.placeholder = null;
      state.activeRun = null;
      state.running = false;
      state.stopping = false;
      updateComposer();
      reportError(error);
    } else {
      state.recovery = null;
      if (!state.stopping) setStatus("暂时无法恢复连接，正在重试…");
      state.reconnectTimer = setTimeout(() => {
        state.reconnectTimer = null;
        if (!state.source) recoverRun(runId);
      }, 1500);
    }
  }
}

function onEvent(runId, type, event) {
  let packet;
  try { packet = JSON.parse(event.data); } catch { return; }
  if (packet?.run_id !== runId || packet.type !== type ||
      !Number.isSafeInteger(packet.seq) || packet.seq <= state.lastSeq) return;
  state.lastSeq = packet.seq;
  const data = packet.payload || {};
  if (TERMINAL.has(type)) {
    finishRun(runId, type.slice(4), data.result, data.can_regenerate);
    return;
  }

  const view = streamViews.get(state.placeholder);
  const stick = nearBottom();
  if (view && (type === "tool.started" || type === "tool.finished")) {
    if (!view.activity) {
      view.activity = createToolActivity();
    }
    updateToolActivity(view.activity, data, type === "tool.started");
    if (view.activity.calls.size && !view.activity.panel.isConnected) {
      state.placeholder.insertBefore(view.activity.panel, view.hint);
      setActivityOpen(view.activity, true);
    }
  } else if (view && type === "answer.started" && data.mode === "stream" &&
             typeof data.answer_id === "string" && data.answer_id && view.answerId !== data.answer_id) {
    view.answerId = data.answer_id;
    view.candidate.textContent = "";
    view.candidate.hidden = true;
    view.hint.textContent = "正在生成回答…";
  } else if (view?.answerId && view.answerId === data.answer_id) {
    if (type === "answer.delta" && typeof data.delta === "string" && data.delta) {
      view.candidate.textContent += data.delta;
      view.candidate.hidden = false;
      view.hint.textContent = "正在生成 · 正文待核对";
    } else if (type === "answer.reset") {
      view.answerId = null;
      view.candidate.textContent = "";
      view.candidate.hidden = true;
      view.hint.textContent = "正在核对，结果会显示在这里。";
    }
  }
  if (stick) scrollToBottom(true);
  if (state.stopping) return;
  if (type === "tool.started") setStatus("正在查询旅行信息…");
  if (type === "model.started") setStatus("正在生成回答…");
  if (["run.started", "tool.finished", "model.responded"].includes(type)) setStatus("查询中，可停止。");
}

function fallbackText(runState, canRegenerate = true) {
  return {
    completed: "本轮已完成。",
    partial: "本轮部分完成，仍有信息待核实。",
    needs_input: "还需要你补充一项信息。",
    failed: canRegenerate ? "本轮查询未完成，可以重新生成。" : "本轮查询未完成。",
    cancelled: canRegenerate ? "已停止本轮查询，可以继续提问或重新生成。" : "已停止本轮查询。",
    interrupted: canRegenerate ? "本轮查询因服务重启而中断，可以重新生成。" : "本轮查询因服务重启而中断。",
  }[runState] || "本轮状态待查。";
}

function finishRun(runId, runState, result, canRegenerate) {
  closeStream();
  const text = (result && result.assistant_text) || fallbackText(runState, canRegenerate);
  const stick = nearBottom();
  const placeholder = state.placeholder;
  const node = assistantNode({ text, run: { run_id: runId, state: runState, result, can_regenerate: canRegenerate },
    runState, liveActivity: streamViews.get(placeholder)?.activity });
  state.placeholder = null;
  if (placeholder && placeholder.isConnected) placeholder.replaceWith(node);
  else log.append(node);
  if (stick) scrollToBottom(true);
  setStatus(result?.result?.kind === "task_submission" ? "任务条件已保存，等待查询。" : {
    completed: "已完成。",
    partial: "已完成，部分信息待核实。",
    needs_input: "待你补充一项信息。",
    failed: canRegenerate === false ? "查询失败。" : "查询失败，可重新生成。",
    cancelled: "已停止。",
    interrupted: "已中断。",
  }[runState] || "");
  state.running = false;
  state.stopping = false;
  state.activeRun = null;
  updateComposer();
  if (state.conversation) refreshConditions(state.conversation.id).catch(reportError);
  const receipt = result?.result;
  if (receipt?.kind === "patch_receipt" && receipt.proposal_id) {
    if (receipt.save_status === "saved" || receipt.save_status === "discarded") {
      finishPatchControls(receipt.proposal_id, receipt.save_status);
    }
    if (receipt.save_status === "saved") refreshPatchedTrip(receipt.trip_id).catch(reportError);
  }
}

async function submit(text, clientId, { append, skill, reasoningEffort, formPatch, taskRequest, resultAction, choiceAction, expectedVersion, suggestionId, formToken, tripRef = state.pendingTripRef }) {
  clearRetry();
  const outgoing = append ? userNode(text) : null;
  if (outgoing) {
    appendNode(outgoing, true);
    $("empty").hidden = true;
  }
  state.running = true;
  updateComposer();
  refreshChoicePrompts();
  setStatus("查询中，可停止。");
  const placeholder = assistantPlaceholder();
  appendNode(placeholder);
  const conversationId = currentConversationId();
  try {
    const response = await api(`/conversations/${conversationId}/messages`, {
      method: "POST", expectedVersion, suggestionId, formToken,
      body: {
        client_request_id: clientId,
        text,
        entry_point: taskRequest ? "frontend_form" : (resultAction || choiceAction) ? "controlled_action" : "chat",
        ...(taskRequest ? { task_request: taskRequest } : {}),
        ...(resultAction ? { result_action: resultAction } : {}),
        ...(choiceAction ? { choice_action: choiceAction } : {}),
        ...(formPatch ? { form_patch: formPatch } : {}),
        ...(tripRef ? { trip_ref: tripRef } : {}),
        ...(skill ? { skill } : {}),
        ...(reasoningEffort ? { reasoning_effort: reasoningEffort } : {}),
      },
    });
    if (currentConversationId() !== conversationId || !placeholder.isConnected) return response;
    state.choiceVersion = null;
    if (tripRef === state.pendingTripRef) state.pendingTripRef = null;
    if (formPatch) state.formDirty.clear();
    state.activeRun = response.run_id;
    if (suggestionId) {
      state.suggestionOutcomes.set(suggestionId, "running");
      syncSuggestionStates({ suggestion_states: { ...state.suggestionStates, [suggestionId]: "submitted" } });
    }
    placeholder.dataset.runId = response.run_id;
    connect(response.run_id, 0, placeholder);
    return response;
  } catch (error) {
    if (currentConversationId() !== conversationId || !placeholder.isConnected) {
      if (taskRequest) throw error;
      return;
    }
    placeholder.remove();
    state.running = false;
    updateComposer();
    refreshChoicePrompts();
    if (error.status === 401) {
      showAuth("登录已过期，请重新登录。");
      if (!taskRequest) return;
    }
    if (taskRequest) {
      outgoing?.remove();
      setStatus("");
      throw error;
    }
    if (choiceAction && [404, 409, 410, 422].includes(error.status)) {
      await selectConversation(conversationId).catch(reportError);
      if (conversationId === currentConversationId() && !state.running) setStatus("候选已变更或过期，请重新核对。");
      return;
    }
    if (error.status === 409 && !resultAction) {
      setStatus("已有查询在进行，正在恢复进度…");
      await selectConversation(state.conversation.id).catch(reportError);
      return;
    }
    if (resultAction && [404, 409, 410, 422].includes(error.status)) {
      setStatus("这项结果当前无法操作，请重新打开旅行工具查询。");
      return;
    }
    setStatus("发送失败：" + error.message);
    showRetry(text, clientId, { tripRef, skill, reasoningEffort, formPatch, taskRequest, resultAction, choiceAction, expectedVersion });
  }
}

async function ensureTaskConversation() {
  if (state.conversation) return currentConversationId();
  const created = await newConversation(false);
  if (!created || currentConversationId() !== created.id) throw new Error("会话已变更，请重新打开查询表单。");
  return created.id;
}

function saveMapSelection(conversation, selection, expectedVersion) {
  if (currentConversationId() !== conversation) throw new Error("会话已切换，请重新打开地图工作台。");
  return api("/conversations/" + encodeURIComponent(conversation) + "/state/map-selection", {
    method: "PATCH", body: selection, expectedVersion,
  });
}

async function submitTravelTask(text, taskRequest, formContext, suggestionId, clientId, reasoningEffort) {
  if (state.running) throw new Error("请等待当前查询完成，或先回到聊天停止查询。");
  return submit(text, clientId, { append: true, taskRequest, expectedVersion: formContext.version,
    formToken: formContext.token, suggestionId, reasoningEffort });
}

async function send() {
  if (state.running) { setStatus("请先停止当前查询。"); return; }
  const input = $("input");
  const text = input.value.trim();
  if (!text) return;
  const skill = $("manual-skill").value;
  const reasoningEffort = $("reasoning-effort").value;
  if (!state.conversation) {
    const created = await newConversation(false);
    if (!created) return;
  }
  const id = currentConversationId();
  const draft = cardDrafts.get(id);
  if (draft?.target && text.startsWith(draft.prefix)) {
    if (!text.slice(draft.prefix.length).trim()) { setStatus("请写下想了解的问题。"); input.focus(); return; }
    input.value = "";
    cardDrafts.delete(id);
    await submit(text, crypto.randomUUID(), { append: true, reasoningEffort,
      resultAction: { ...draft.target, action: "ask" } });
    return;
  }
  cardDrafts.delete(id);
  const changes = {};
  for (const field of $("trip-conditions-fields").elements) {
    if (state.formDirty.has(field.name) && field.value.trim()) {
      if (!field.reportValidity()) return;
      if (field.name === "child_ages") {
        const ages = field.value.trim().split(/[、，, ]+/).map(Number);
        if (ages.some((age) => age > 17)) {
          $("trip-conditions-status").textContent = "请填写 0 到 17 周岁的儿童年龄。";
          return;
        }
        changes[field.name] = ages;
      } else {
        changes[field.name] = field.type === "number" ? field.valueAsNumber : field.value.trim();
      }
    }
  }
  const formPatch = Object.keys(changes).length ? { form_version: state.formVersion, changes } : null;
  input.value = "";
  $("manual-skill").value = "";
  $("manual-skill").dispatchEvent(new Event("change"));
  await submit(text, crypto.randomUUID(), { append: true, skill, reasoningEffort, formPatch });
}

function clearRetry() {
  $("retry-slot").replaceChildren();
}

function showRetry(text, clientId, options) {
  const slot = $("retry-slot");
  slot.replaceChildren();
  if (!text) return;
  const retry = button("重试发送", () => submit(text, clientId, { ...options, append: false }));
  slot.append(retry);
  retry.focus();
}

async function regenerate(runId, requestId = crypto.randomUUID()) {
  if (state.running) { setStatus("请先停止当前查询。"); return; }
  clearRetry();
  state.running = true;
  updateComposer();
  setStatus("查询中，可停止。");
  const placeholder = assistantPlaceholder("正在重新生成…");
  appendNode(placeholder);
  try {
    const response = await api(`/runs/${encodeURIComponent(runId)}/regenerate`, {
      method: "POST",
      body: { client_request_id: requestId },
    });
    if (!placeholder.isConnected) return;
    state.activeRun = response.run_id;
    placeholder.dataset.runId = response.run_id;
    connect(response.run_id, 0, placeholder);
  } catch (error) {
    if (!placeholder.isConnected) return;
    placeholder.remove();
    state.running = false;
    updateComposer();
    if (!error.status) $("retry-slot").append(button("重试重新生成", () => regenerate(runId, requestId)));
    setStatus("重新生成失败：" + error.message);
    if (error.status === 401) showAuth("登录已过期，请重新登录。");
  }
}

async function stop() {
  const runId = state.activeRun;
  if (!runId || state.stopping) return;
  state.stopping = true;
  updateComposer();
  setStatus("正在停止…");
  try {
    await api(`/runs/${encodeURIComponent(runId)}/cancel`, { method: "POST" });
  } catch (error) {
    if (state.activeRun !== runId) return;
    state.stopping = false;
    updateComposer();
    setStatus("停止失败：" + error.message);
  }
}

async function copyText(text, control) {
  try {
    await navigator.clipboard.writeText(text);
    flash(control);
    return;
  } catch { /* fall back below */ }
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  document.body.append(area);
  area.select();
  try {
    document.execCommand("copy");
    flash(control);
  } catch {
    setStatus("复制失败，请手动选择文本。");
  } finally {
    area.remove();
  }
}

function flash(control) {
  if (!control) return;
  const previous = control.textContent;
  control.textContent = "已复制";
  setTimeout(() => { control.textContent = previous; }, 1400);
}

async function newConversation(focus) {
  try {
    const created = await api("/conversations", { method: "POST", body: { title: "新会话" } });
    state.conversations.unshift({ id: created.id, title: created.title, created_at: created.created_at });
    await selectConversation(created.id);
    if (focus) $("input").focus();
    return created;
  } catch (error) {
    reportError(error);
    return null;
  }
}

function startRename(conversation) {
  if (!conversation) return;
  state.renaming = conversation;
  $("rename-input").value = conversation.title;
  $("rename-form").hidden = false;
  $("rename-chat").hidden = true;
  $("rename-input").focus();
  $("rename-input").select();
}

function endRename() {
  state.renaming = null;
  $("rename-form").hidden = true;
  $("rename-chat").hidden = false;
  $("rename-chat").focus();
}

async function saveRename() {
  const title = $("rename-input").value.trim();
  if (!title || !state.renaming) return;
  const conversation = state.renaming;
  try {
    const updated = await api(`/conversations/${encodeURIComponent(conversation.id)}`, {
      method: "PATCH",
      body: { title },
    });
    conversation.title = updated.title;
    if (state.conversation && state.conversation.id === conversation.id) {
      $("conversation-title").textContent = updated.title;
    }
    renderConversations();
    endRename();
    setSideStatus("已重命名。");
  } catch (error) {
    setSideStatus("重命名失败：" + error.message);
  }
}

async function deleteConversation(conversation) {
  if (!confirm(`删除会话“${conversation.title}”？聊天记录会从本机数据库移除。`)) return;
  try {
    await api(`/conversations/${encodeURIComponent(conversation.id)}`, { method: "DELETE" });
    state.conversations = state.conversations.filter((item) => item.id !== conversation.id);
    if (state.conversation && state.conversation.id === conversation.id) {
      closeStream();
      composerDrafts.delete(conversation.id);
      cardDrafts.delete(conversation.id);
      $("input").value = "";
      state.conversation = null;
      clearRetry();
      state.running = false;
      state.stopping = false;
      state.activeRun = null;
      state.placeholder = null;
      log.replaceChildren();
      localStorage.removeItem("travel.conversation");
      updateComposer();
      showEmpty();
      if (state.conversations[0]) await selectConversation(state.conversations[0].id);
    }
    renderConversations();
    setSideStatus("已删除。");
  } catch (error) {
    setSideStatus("删除失败：" + error.message);
  }
}

async function authenticate(kind) {
  const username = $("auth-username").value.trim();
  const password = $("auth-password").value;
  if (!username || !password) {
    $("auth-status").textContent = "请输入账号和密码。";
    return;
  }
  $("auth-status").textContent = kind === "login" ? "正在登录…" : "正在注册…";
  try {
    const me = await api("/auth/" + kind, { method: "POST", body: { username, password } });
    state.me = me;
    state.csrf = me.csrf_token;
    notifySessionChange();
    $("auth-password").value = "";
    await enterApp();
  } catch (error) {
    if (kind === "login" && error.status === 401) {
      $("auth-status").textContent = "账号或密码不正确，请重新输入。";
      return;
    }
    if (kind === "register" && error.status === 409) {
      $("auth-status").textContent = "这个账号已被使用，请登录或更换账号。";
      return;
    }
    $("auth-status").textContent = kind === "register"
      ? "注册失败：" + error.message + "（账号 3–64 位字母数字，密码至少 12 位）"
      : "登录失败：" + error.message;
  }
}

let composing = false;

function bindEvents() {
  $("auth-form").addEventListener("submit", (event) => {
    event.preventDefault();
    authenticate("login");
  });
  $("auth-register").addEventListener("click", () => authenticate("register"));

  $("new-chat").addEventListener("click", () => newConversation(true).catch(reportError));
  $("logout").addEventListener("click", async () => {
    try { await api("/auth/logout", { method: "POST", body: {} }); } catch { /* session already gone */ }
    state.me = null;
    state.csrf = null;
    notifySessionChange();
    showAuth("已退出登录。");
  });

  $("composer").addEventListener("submit", (event) => {
    event.preventDefault();
    send().catch(reportError);
  });
  $("stop").addEventListener("click", () => stop().catch(reportError));

  const input = $("input");
  input.addEventListener("compositionstart", () => { composing = true; });
  input.addEventListener("compositionend", () => { composing = false; });
  input.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.shiftKey) return;
    if (composing || event.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    if (!state.running) $("composer").requestSubmit();
  });

  $("rename-chat").addEventListener("click", () => startRename(state.conversation));
  $("rename-cancel").addEventListener("click", endRename);
  $("rename-form").addEventListener("submit", (event) => {
    event.preventDefault();
    saveRename().catch(reportError);
  });
  $("rename-input").addEventListener("keydown", (event) => {
    if (event.key === "Escape") { event.preventDefault(); endRename(); }
  });
  $("delete-chat").addEventListener("click", () => {
    if (state.conversation) deleteConversation(state.conversation).catch(reportError);
  });

  $("toggle-sidebar").addEventListener("click", () => {
    const open = $("app").classList.toggle("sidebar-open");
    $("toggle-sidebar").setAttribute("aria-expanded", String(open));
    if (open) $("close-sidebar").focus();
  });
  function closeSidebar() {
    $("app").classList.remove("sidebar-open");
    $("toggle-sidebar").setAttribute("aria-expanded", "false");
    $("toggle-sidebar").focus();
  }
  $("close-sidebar").addEventListener("click", closeSidebar);
  $("sidebar").addEventListener("keydown", event => {
    if (event.key === "Escape" && $("app").classList.contains("sidebar-open")) closeSidebar();
  });

  window.addEventListener("online", () => {
    if (state.activeRun && !state.source) recoverRun(state.activeRun);
  });
}

async function boot() {
  const skillGuide = {
    weather: "例如：明天贵阳天气怎么样？",
    itinerary: "例如：12月5日起两位成人在贵阳玩两天，预算1500元。",
    export: "先打开已保存行程，再输入：导出 PDF。",
  };
  const input = $("input");
  const originalPlaceholder = input.placeholder;
  $("manual-skill").addEventListener("change", event => {
    input.placeholder = skillGuide[event.target.value] || originalPlaceholder;
  });
  bindEvents();
  try {
    const me = await api("/auth/me");
    state.me = me;
    state.csrf = me.csrf_token;
    await enterApp();
  } catch (error) {
    if (error.status === 401) showAuth();
    else showFatal("本地服务暂不可用：" + error.message);
  }
}

boot();
