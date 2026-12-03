import { openTask, mapNavigationKey } from "../task-home.js";

const entry = document.getElementById("map-workbench-entry");
const status = document.getElementById("status");
let account, navigation, valid = true;

async function api(path, options = {}) {
  if (!valid) throw new Error("账号已变更，请返回聊天。");
  const headers = {};
  if (Number.isSafeInteger(options.expectedVersion)) headers["If-Match"] = `"${options.expectedVersion}"`;
  if (options.formToken) headers["X-Task-Form"] = options.formToken;
  if (options.suggestionId) headers["X-Task-Suggestion"] = options.suggestionId;
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    headers["X-CSRF-Token"] = account.csrf_token;
  }
  let response;
  try {
    response = await fetch(`/api/v2${path}`, {method: options.method || "GET", headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body), credentials: "same-origin"});
  } catch {
    throw new Error("网络连接中断，请检查连接后重试。");
  }
  const data = await response.json().catch(() => null);
  if (response.ok) return data;
  if (response.status === 401 && account) revoke();
  const error = new Error(({401: "请重新登录。", 403: "会话授权已失效。", 404: "会话不存在。",
    409: "内容已变更或已有查询在运行。", 410: "这项操作已过期。", 422: "请检查填写的内容。"})[response.status] ||
    "服务暂时无法响应，请稍后再试。");
  error.status = response.status;
  error.code = data?.error?.code;
  throw error;
}

function revoke() {
  if (!valid) return;
  valid = false;
  try { sessionStorage.removeItem(mapNavigationKey); } catch { /* The view is still cleared below. */ }
  document.querySelector("#map-workbench dialog[open]")?.close("expired");
  entry.hidden = false;
  status.textContent = "登录状态已变更。请返回聊天重新打开地图。";
}

async function checkAccount(event) {
  if (event.type === "storage" && event.key !== "travel.auth.changed") return;
  if (!account || !valid || (document.hidden && event.type !== "storage")) return;
  try {
    const me = await api("/auth/me");
    if (me.id !== account.id || me.csrf_token !== account.csrf_token) revoke();
  } catch { /* Existing controls retain unsaved input if the connection drops. */ }
}

async function start() {
  try {
    navigation = JSON.parse(sessionStorage.getItem(mapNavigationKey));
    if (!navigation?.owner || !navigation.scope) throw new Error("请从聊天中的地图入口打开工作台。");
    const [user, owner] = JSON.parse(navigation.scope);
    account = await api("/auth/me");
    if (user !== account.id || owner !== navigation.owner) {
      revoke();
      return;
    }
    const conversation = `/conversations/${encodeURIComponent(owner)}`;
    // Resolve ownership before fetching the catalog or mounting any map.
    await api(`${conversation}/state`);
    window.api = api;
    window.currentConversationId = () => owner;
    window.ensureTaskConversation = () => owner;
    window.currentTaskScope = () => navigation.scope;
    window.saveMapSelection = (id, selection, expectedVersion) => {
      if (!valid || id !== owner) throw new Error("会话已变更。请重新打开地图工作台。");
      return api(`${conversation}/state/map-selection`, {method: "PATCH", body: selection, expectedVersion});
    };
    window.submitTravelTask = async (text, taskRequest, formContext, suggestionId, requestId, reasoning) => {
      const receipt = await api(`${conversation}/messages`, {method: "POST", expectedVersion: formContext.version,
        formToken: formContext.token, suggestionId, body: {client_request_id: requestId, text,
          entry_point: "frontend_form", task_request: taskRequest,
          ...(navigation.tripRef ? {trip_ref: navigation.tripRef} : {}),
          ...(reasoning ? {reasoning_effort: reasoning} : {})}});
      if (receipt?.run_id && navigation.tripRef) {
        navigation.tripRef = null;
        try { sessionStorage.setItem(mapNavigationKey, JSON.stringify(navigation)); } catch { /* Receipt is durable. */ }
      }
      return receipt;
    };
    const saved = navigation.suggestion;
    const suggestion = saved ? {...saved, setDraftComplete() {}, currentVersion: async () => {
      const state = await api(`${conversation}/state`);
      return saved.id ? state.suggestion_states?.[saved.id] === "ready" ? state.version : null
        : state.version === saved.version ? state.version : null;
    }} : null;
    window.mapWorkspaceReasoning = navigation.reasoning;
    document.addEventListener("visibilitychange", checkAccount);
    window.addEventListener("focus", checkAccount);
    window.addEventListener("storage", checkAccount);
    window.addEventListener("pageshow", event => { if (event.persisted) location.reload(); });
    await openTask("map", entry.querySelector("a"), suggestion, navigation.mapSearch);
    entry.hidden = Boolean(document.querySelector("#map-workbench dialog[open]"));
  } catch (error) {
    if (valid) status.textContent = error.message;
  }
}

start();
