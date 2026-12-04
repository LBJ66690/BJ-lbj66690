import rail from "./rail-search.js";
import flight from "./flight-search.js";
import hotel from "./hotel-search.js";
import map from "./map-picker.js";
import itinerary from "./itinerary-form.js";
import { catalogField, bindStation } from "./catalog-fields.js";
import { suggestionCard } from "./task-suggestion.js";

import { buildMapPanel } from "./map/map-panel.js";
import { mapFrame } from "./map/frame-client.js";
import { routeMap } from "./map/map-route.js";

window.travelRouteMap = routeMap;

if (new URLSearchParams(location.search).has("edition")) await import("../editions/workspace.js");

const tasks = { rail, flight, hotel, map, itinerary };
window.travelTaskSuggestion = (suggestion, checkVersion, owner, runId) => {
  const kind = Object.keys(tasks).find(key => tasks[key].taskType && tasks[key].taskType === suggestion.task_type);
  if (!kind) return null;
  const id = suggestion.suggestion_id;
  const key = ["travel.cancelledSuggestion", owner, runId, kind].join(".");
  const isDismissed = () => !id && localStorage.getItem(key) === "1";
  async function currentVersion() {
    if (isDismissed()) return null;
    const version = await checkVersion();
    return isDismissed() ? null : version;
  }
  const draftId = id || runId;
  async function dismiss() {
    if (id) {
      await window.api("/conversations/" + encodeURIComponent(owner) + "/suggestions/" +
        encodeURIComponent(id) + "/cancel", { method: "POST", body: {} });
      await window.refreshConditions(owner);
    } else {
      localStorage.setItem(key, "1");
    }
    saveDraft(formKey(window.currentTaskScope(), kind, draftId), null);
  }
  const draftComplete = () => readDraft(formKey(window.currentTaskScope(), kind, draftId))?.complete;
  return suggestionCard(tasks[kind], suggestion, currentVersion,
    (opener, values, setDraftComplete) => openTask(kind, opener, { values, currentVersion, id, draftId, setDraftComplete }),
    { isDismissed, dismiss, draftComplete });
};
const drafts = new Map();
const storedForms = new Set(["flight_search", "rail_search", "hotel_search"]);
const mapWorkspace = document.getElementById("map-workbench");
export const mapNavigationKey = "travel.map.workspace";
// Only the separately served editions have this server-selected attribute.
function workspaceUrl(path) {
  const edition = document.documentElement.dataset.edition;
  return edition ? path + "?edition=" + encodeURIComponent(edition) : path;
}
let opening = false;
function formKey(scope, kind, suggestionId) {
  return "travel.form." + JSON.stringify([scope, kind, suggestionId || null]);
}

function readDraft(key) {
  if (drafts.has(key)) return drafts.get(key);
  try { return JSON.parse(sessionStorage.getItem(key)); } catch { return null; }
}

function saveDraft(key, draft) {
  if (draft) drafts.set(key, draft);
  else drafts.delete(key);
  try {
    if (draft) sessionStorage.setItem(key, JSON.stringify(draft));
    else sessionStorage.removeItem(key);
  } catch { /* The page-local draft is still available. */ }
}
const dialog = document.createElement("dialog");
dialog.className = mapWorkspace ? "travel-task-dialog workspace-inline" : "travel-task-dialog";
dialog.setAttribute("aria-labelledby", "task-panel-title");
(mapWorkspace || document.body).append(dialog);

function element(tag, className, text) {
  const item = document.createElement(tag);
  if (className) item.className = className;
  if (text) item.textContent = text;
  return item;
}

function action(text, className, handler) {
  const button = element("button", className, text);
  button.type = "button";
  button.addEventListener("click", handler);
  return button;
}

function makeField(field, saved) {
  const label = element("label", "task-field", field.label);
  const input = document.createElement(field.type === "select" ? "select" : "input");
  if (field.options) {
    if (saved === "") input.add(new Option("请选择" + field.label, ""));
    for (const value of field.options) input.add(new Option(value.label ?? value, value.value ?? value));
  } else {
    input.type = field.type;
  }
  input.name = field.name;
  input.required = !field.optional;
  if (field.type === "text") input.maxLength = 120;
  if (field.placeholder) input.placeholder = field.placeholder;
  if (field.min !== undefined) input.min = field.min;
  if (field.max !== undefined) input.max = field.max;
  input.value = saved ?? field.value ?? input.value;
  label.append(input);
  return label;
}

function readTask(form) {
  const values = Object.fromEntries(new FormData(form));
  for (const [name, value] of Object.entries(values)) {
    values[name] = value !== "" && form.elements.namedItem(name).type === "number" ? Number(value) : value.trim();
  }
  return values;
}

function renderSample(result, sample) {
  const header = element("h3", "", "静态示例");
  result.replaceChildren(header, element("strong", "", sample.title));
  if (sample.stops) {
    const stops = element("ol", "task-route");
    for (const stop of sample.stops) stops.append(element("li", "", stop));
    result.append(stops);
  }
  for (const detail of sample.details) result.append(element("p", "", detail));
  result.append(element("small", "", "此示例用于预览展示格式，未进行实时查询。"));
}

export async function openTask(kind, opener, suggestion, mapSearch = null) {
  if (opening || dialog.open) return;
  opening = true;
  try {
    if (kind === "map" && !mapWorkspace) {
      const owner = await window.ensureTaskConversation();
      const scope = window.currentTaskScope();
      const version = suggestion ? await suggestion.currentVersion() : null;
      if (window.currentTaskScope() !== scope || (suggestion && version == null)) return;
      const record = suggestion ? {values: suggestion.values, id: suggestion.id, draftId: suggestion.draftId, version} : null;
      sessionStorage.setItem(mapNavigationKey, JSON.stringify({owner, scope, suggestion: record, mapSearch,
        reasoning: document.getElementById("reasoning-effort").value, ...window.mapNavigationContext()}));
      location.assign(workspaceUrl("/map-workspace"));
      return;
    }
    await mountTask(kind, opener, suggestion, mapSearch);
  } catch (error) {
    document.getElementById("status").textContent = error.message;
  } finally {
    opening = false;
  }
}

async function mountTask(kind, opener, suggestion, mapSearch) {
  const task = tasks[kind];
  const owner = task.taskType ? await window.ensureTaskConversation() : window.currentConversationId();
  const scope = window.currentTaskScope();
  const draftKey = formKey(scope, kind, suggestion?.draftId);
  let draft = readDraft(draftKey);
  const records = storedForms.has(task.taskType) && !suggestion
    ? await window.api("/conversations/" + encodeURIComponent(owner) + "/runs?limit=100")
    : null;
  if (window.currentTaskScope() !== scope) return;
  const contextId = JSON.parse(scope)[2] ?? 1;
  const matchingRuns = records?.items.filter(run => run.submission_only && !run.suggestion_id &&
    run.task_snapshot?.task_type === task.taskType && run.task_snapshot.trip_context_id === contextId) || [];
  const matched = draft && matchingRuns.find(run => run.client_request_id === draft.requestId);
  if (matched) {
    saveDraft(draftKey, null);
    draft = null;
  }
  const recorded = matched || matchingRuns[0];
  const recordedValues = recorded?.task_snapshot.parameters;
  const saved = draft?.values ?? suggestion?.values ?? (recordedValues &&
    Object.fromEntries(Object.entries(recordedValues).map(([key, value]) => [key, String(value)])));
  let submitted = !draft && Boolean(recorded);
  const form = element("form", "task-form");
  let destroyMap;
  let submitting = false, returnAfterSubmit = false;
  if (kind === "map") form.classList.add("map-form");
  const header = element("header", "task-panel-head");
  const title = element("h2", "", task.title);
  title.id = "task-panel-title";
  header.append(title, action("返回聊天", "task-close", () => {
    dialog.close();
  }));
  const fields = element("div", "task-fields");
  let requestId = draft?.requestId || crypto.randomUUID();
  let reasoningEffort = draft?.reasoningEffort;
  let formContext = null;
  const result = element("section", "task-sample");
  result.setAttribute("aria-live", "polite");
  result.hidden = true;
  const actions = element("div", "task-actions");
  const preview = element("button", "", "查看静态示例");
  preview.type = "submit";
  preview.value = "preview";
  const compose = element("button", "primary", submitted ? "已提交" : task.taskType ? "开始查询" : "带入聊天");
  compose.type = "submit";
  compose.value = "compose";
  if (!task.taskType) actions.append(preview);
  actions.append(compose);
  const status = element("p", "task-status");
  status.setAttribute("role", "status");
  form.append(header);
  if (task.note) form.append(element("p", "task-note", task.note));
  form.append(fields, result, status, actions);
  let version = 0;
  form.addEventListener("input", event => {
    if (kind === "map" && !task.fields.some(field => field.name === event.target.name)) return;
    for (const field of task.fields) form.elements.namedItem(field.name)?.setCustomValidity("");
    requestId = crypto.randomUUID();
    reasoningEffort = undefined;
    if (submitted) {
      submitted = false;
      compose.textContent = "开始查询";
      compose.disabled = !formContext;
    }
    const complete = form.checkValidity() && !task.validate?.(readTask(form));
    saveDraft(draftKey, { values: Object.fromEntries(new FormData(form)), requestId, complete });
    suggestion?.setDraftComplete(complete);
    result.hidden = true;
    if (formContext || !task.taskType) {
      status.textContent = complete && task.taskType ? "条件已填齐，请确认后开始查询。" : "";
    }
    preview.disabled = false;
    version++;
  });
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (compose.disabled) return;
    const data = readTask(form);
    const blank = task.fields.find(field => !field.optional && data[field.name] === "");
    const error = blank ? [blank.name, "请填写" + blank.label + "。"] : task.validate?.(data);
    if (error) {
      const field = form.elements.namedItem(error[0]);
      field.setCustomValidity(error[1]);
      field.reportValidity();
      return;
    }
    if (task.taskType) {
      const label = name => {
        const option = form.elements.namedItem(name).selectedOptions[0];
        return option?.dataset.label || option?.text || "";
      };
      compose.disabled = true;
      fields.inert = true;
      reasoningEffort ??= mapWorkspace ? window.mapWorkspaceReasoning : document.getElementById("reasoning-effort").value;
      const submittedId = requestId;
      saveDraft(draftKey, { values: Object.fromEntries(new FormData(form)), requestId, reasoningEffort, complete: true });
      status.textContent = "正在提交查询…";
      function expireMapSuggestion() {
        saveDraft(draftKey, null);
        destroyMap?.();
        fields.replaceChildren();
        status.textContent = "表单已过期，请返回聊天，重新确认条件或重新描述这次查询。";
      }
      try {
        if (kind === "map" && suggestion && await suggestion.currentVersion() == null) {
          expireMapSuggestion();
          return;
        }
        if (!form.isConnected || !dialog.open) return;
        if (window.currentTaskScope() !== scope || !formContext) {
          status.textContent = "表单已过期，已保留输入。请关闭后重新打开并确认。";
          return;
        }
        submitting = true;
        const receipt = await window.submitTravelTask(task.prompt(data, label), {
          task_type: task.taskType, parameters: task.parameters(data),
        }, formContext, suggestion?.id, submittedId, reasoningEffort);
        if (receipt?.run_id && readDraft(draftKey)?.requestId === submittedId) saveDraft(draftKey, null);
        if (dialog.open && form.isConnected && requestId === submittedId) dialog.close("sent");
      } catch (error) {
        if (!form.isConnected || !dialog.open) return;
        if ([403, 409, 410].includes(error.status)) {
          if (kind === "map" && suggestion) {
            expireMapSuggestion();
            return;
          }
          status.textContent = "表单已过期或正在其他页面处理，已保留输入。请关闭后重新打开并确认。";
          formContext = null;
          return;
        }
        status.textContent = error.message;
        compose.disabled = false;
      } finally {
        submitting = false;
        fields.inert = false;
        if (returnAfterSubmit) location.replace(workspaceUrl("/chat"));
      }
      return;
    }
    if (event.submitter === compose) {
      const input = document.getElementById("input");
      const text = task.prompt(data);
      const next = input.value ? input.value + "\n" + text : text;
      if (input.maxLength >= 0 && next.length > input.maxLength) {
        status.textContent = "聊天草稿已满，请先缩短原有内容后再带入。";
        return;
      }
      input.value = next;
      input.dispatchEvent(new Event("input", { bubbles: true }));
      dialog.close("compose");
      return;
    }
    const requestVersion = ++version;
    status.textContent = "正在准备静态示例…";
    preview.disabled = true;
    requestAnimationFrame(() => requestAnimationFrame(() => {
      if (!dialog.open || !form.isConnected || requestVersion !== version) return;
      renderSample(result, task.sample);
      result.hidden = false;
      status.textContent = "";
      preview.disabled = false;
      result.scrollIntoView({ block: "nearest" });
    }));
  });
  dialog.replaceChildren(form);
  dialog.returnValue = "";
  dialog.addEventListener("close", () => {
    destroyMap?.();
    if (mapWorkspace) {
      dialog.replaceChildren();
      if (dialog.returnValue === "expired") return;
      if (submitting) {
        returnAfterSubmit = true;
        const entry = document.getElementById("map-workbench-entry");
        entry.hidden = false;
        entry.querySelector("a").hidden = true;
        document.getElementById("status").textContent = "正在提交路线查询，完成后将返回聊天。";
      } else location.replace(workspaceUrl("/chat"));
      return;
    }
    if (!document.getElementById("app").hidden) {
      (["compose", "sent"].includes(dialog.returnValue) ? document.getElementById("input") : opener).focus();
    }
  }, { once: true });
  if (mapWorkspace) dialog.show();
  else dialog.showModal();
  const statePath = "/conversations/" + encodeURIComponent(owner) + "/state";
  const query = new URLSearchParams({form_type: task.taskType});
  if (suggestion?.id) query.set("suggestion_id", suggestion.id);
  const readForm = () => window.api(statePath + "?" + query);
  let mapState;
  if (task.taskType) {
    compose.disabled = true;
    status.textContent = "正在核对旅行条件…";
    try {
      const snapshot = await readForm();
      if (kind === "map") mapState = snapshot;
      if (!dialog.open || !form.isConnected) return;
      if (window.currentTaskScope() === scope) formContext = snapshot.form_context;
    } catch {
      // Keep the saved fields visible even when this suggestion is no longer actionable.
    }
  }
  const needsOptions = task.fields.some(field => ["city", "area", "catalog"].includes(field.type));
  let options;
  if (needsOptions) {
    compose.disabled = true;
    status.textContent = "正在读取地点目录…";
    try {
      options = await window.api("/chat/task-options");
    } catch {
      status.textContent = "地点目录暂时无法读取。请返回聊天后重新打开。";
      return;
    }
    if (!dialog.open || !form.isConnected) return;
  }
  if (kind === "map" && !mapState) mapState = await window.api(statePath).catch(() => null);
  if (!dialog.open || !form.isConnected) return;
  if (task.taskType) {
    compose.disabled = submitted || !formContext;
    status.textContent = submitted ? "条件已提交，查询结果请查看聊天。" :
      formContext ? "" : "表单已过期，已保留输入。请关闭后重新打开并确认。";
  }
  if (kind === "map") {
    const mapDraftKey = formKey(JSON.parse(scope).slice(0, 2), "map-selection");
    destroyMap = buildMapPanel(fields, options, suggestion?.values, {
      snapshot: mapState,
      draft: readDraft(mapDraftKey),
      remember: draft => saveDraft(mapDraftKey, draft),
      draftForReload: () => readDraft(mapDraftKey),
      load: () => window.api(statePath),
      save: (selection, version) => window.saveMapSelection(owner, selection, version),
      setBusy: busy => { compose.disabled = busy || !formContext; },
      refreshRouteContext: async version => {
        formContext = null;
        compose.disabled = true;
        const snapshot = await readForm().catch(() => null);
        if (!dialog.open || !form.isConnected || window.currentTaskScope() !== scope) return;
        if (snapshot?.version === version) formContext = snapshot.form_context;
        compose.disabled = !formContext;
        status.textContent = formContext ? "" : "路线查询条件已过期，请重新打开工作台。";
      },
    }, mapFrame, mapSearch);
  }
  for (const field of task.fields) {
    if (kind === "map" && field.type === "catalog") continue;
    const catalog = ["city", "station", "area", "catalog"].includes(field.type);
    fields.append(catalog ? catalogField(field, options, saved?.[field.name]) : makeField(field, saved?.[field.name]));
  }
  for (const field of task.fields.filter(field => field.type === "station")) {
    bindStation(form, field, options, saved?.[field.name], suggestion ? null : window.api);
  }
}

document.addEventListener("click", event => {
  const trigger = event.target.closest("[data-task]");
  if (!trigger) return;
  const switcher = trigger.closest("details.task-switcher");
  const opener = switcher?.querySelector("summary") ?? trigger;
  if (switcher) switcher.open = false;
  if (trigger.dataset.task === "chat") {
    document.getElementById("input").focus();
  } else if (Object.hasOwn(tasks, trigger.dataset.task)) {
    openTask(trigger.dataset.task, opener);
  }
});

const app = document.getElementById("app");
if (app) new MutationObserver(() => {
  if (app.hidden) {
    if (dialog.open) dialog.close();
    dialog.replaceChildren();
    drafts.clear();
  }
}).observe(app, { attributes: true, attributeFilter: ["hidden"] });
