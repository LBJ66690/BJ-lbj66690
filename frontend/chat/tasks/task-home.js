import rail from "./rail-search.js";
import flight from "./flight-search.js";
import hotel from "./hotel-search.js";
import map from "./map-picker.js";
import itinerary from "./itinerary-form.js";
import { catalogField, bindStation } from "./catalog-fields.js";
import { suggestionCard } from "./task-suggestion.js";

import { buildMapPanel } from "./map/map-panel.js";
import { routeMap } from "./map/map-route.js";

window.travelRouteMap = routeMap;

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
    drafts.delete(formKey(window.currentTaskScope(), kind, draftId));
  }
  const draftComplete = () => drafts.get(formKey(window.currentTaskScope(), kind, draftId))?.complete;
  return suggestionCard(tasks[kind], suggestion, currentVersion,
    (opener, values, setDraftComplete) => openTask(kind, opener, { values, currentVersion, id, draftId, setDraftComplete }),
    { isDismissed, dismiss, draftComplete });
};
const drafts = new Map();
function formKey(scope, kind, suggestionId) {
  return JSON.stringify([scope, kind, suggestionId || null]);
}
const dialog = document.createElement("dialog");
dialog.className = "travel-task-dialog";
dialog.setAttribute("aria-labelledby", "task-panel-title");
document.body.append(dialog);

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

async function openTask(kind, opener, suggestion) {
  const task = tasks[kind];
  const form = element("form", "task-form");
  let destroyMap;
  if (kind === "map") form.classList.add("map-form");
  const header = element("header", "task-panel-head");
  const title = element("h2", "", task.title);
  title.id = "task-panel-title";
  header.append(title, action("返回聊天", "task-close", () => {
    dialog.close();
  }));
  const fields = element("div", "task-fields");
  const scope = window.currentTaskScope();
  const draftKey = formKey(scope, kind, suggestion?.draftId);
  const draft = drafts.get(draftKey);
  const saved = draft?.values ?? suggestion?.values;
  let requestId = draft?.requestId || crypto.randomUUID();
  const result = element("section", "task-sample");
  result.setAttribute("aria-live", "polite");
  result.hidden = true;
  const actions = element("div", "task-actions");
  const preview = element("button", "", "查看静态示例");
  preview.type = "submit";
  preview.value = "preview";
  const compose = element("button", "primary", task.taskType ? "开始查询" : "带入聊天");
  compose.type = "submit";
  compose.value = "compose";
  if (!task.taskType) actions.append(preview);
  actions.append(compose);
  const status = element("p", "task-status");
  status.setAttribute("role", "status");
  form.append(header);
  if (task.note) form.append(element("p", "task-note", task.note));
  form.append(fields, result, status, actions);
  let openingVersion = null;
  let version = 0;
  form.addEventListener("input", () => {
    for (const field of task.fields) form.elements.namedItem(field.name).setCustomValidity("");
    requestId = crypto.randomUUID();
    const complete = form.checkValidity() && !task.validate?.(readTask(form));
    drafts.set(draftKey, { values: Object.fromEntries(new FormData(form)), requestId, complete });
    suggestion?.setDraftComplete(complete);
    result.hidden = true;
    status.textContent = complete && task.taskType ? "条件已填齐，请确认后开始查询。" : "";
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
      status.textContent = "正在提交查询…";
      function expire() {
        drafts.delete(draftKey);
        fields.replaceChildren();
        status.textContent = "表单已过期，请返回聊天，重新确认条件或重新描述这次查询。";
      }
      try {
        if (window.currentTaskScope() !== scope) {
          expire();
          return;
        }
        const version = suggestion ? await suggestion.currentVersion() : openingVersion;
        if (suggestion && version == null) {
          expire();
          return;
        }
        if (!form.isConnected || !dialog.open) return;
        await window.submitTravelTask(task.prompt(data, label), {
          task_type: task.taskType, parameters: task.parameters(data),
        }, version, suggestion?.id, requestId);
        drafts.delete(draftKey);
        if (dialog.open && form.isConnected) dialog.close("sent");
      } catch (error) {
        if ([409, 410].includes(error.status)) {
          // A sibling may have finished between the version check and submission.
          if (suggestion && await suggestion.currentVersion().catch(() => null) != null) {
            status.textContent = "旅行条件已更新，请核对后再次确认。";
            compose.disabled = false;
            return;
          }
          expire();
          return;
        }
        status.textContent = error.message;
        compose.disabled = false;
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
    if (!document.getElementById("app").hidden) {
      (["compose", "sent"].includes(dialog.returnValue) ? document.getElementById("input") : opener).focus();
    }
  }, { once: true });
  dialog.showModal();
  const owner = window.currentConversationId();
  if (task.taskType && owner && !suggestion) {
    compose.disabled = true;
    status.textContent = "正在核对旅行条件…";
    try {
      openingVersion = await window.refreshConditions(owner);
      if (!dialog.open || !form.isConnected) return;
      if (openingVersion == null || window.currentTaskScope() !== scope) {
        status.textContent = "旅行已切换，请返回聊天后重新打开。";
        return;
      }
      status.textContent = "";
      compose.disabled = false;
    } catch {
      status.textContent = "暂时无法核对旅行条件，请返回聊天后重新打开。";
      return;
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
    status.textContent = "";
    compose.disabled = false;
  }
  if (kind === "map") destroyMap = buildMapPanel(fields, options, saved);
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
new MutationObserver(() => {
  if (app.hidden) {
    if (dialog.open) dialog.close();
    dialog.replaceChildren();
    drafts.clear();
  }
}).observe(app, { attributes: true, attributeFilter: ["hidden"] });
