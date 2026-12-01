import rail from "./rail-search.js";
import flight from "./flight-search.js";
import hotel from "./hotel-search.js";
import map from "./map-picker.js";
import itinerary from "./itinerary-form.js";

const tasks = { rail, flight, hotel, map, itinerary };
const drafts = new Map();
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
    for (const value of field.options) input.add(new Option(value, value));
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

function readTask(form, kind) {
  const values = Object.fromEntries(new FormData(form));
  for (const [name, value] of Object.entries(values)) {
    values[name] = form.elements.namedItem(name).type === "number" ? Number(value) : value.trim();
  }
  return { kind, ...values };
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

function openTask(kind, opener) {
  const task = tasks[kind];
  const form = element("form", "task-form");
  const header = element("header", "task-panel-head");
  const title = element("h2", "", task.title);
  title.id = "task-panel-title";
  header.append(title, action("返回聊天", "task-close", () => {
    dialog.close();
  }));
  const fields = element("div", "task-fields");
  const saved = drafts.get(kind);
  for (const field of task.fields) fields.append(makeField(field, saved?.[field.name]));
  const result = element("section", "task-sample");
  result.setAttribute("aria-live", "polite");
  result.hidden = true;
  const actions = element("div", "task-actions");
  const preview = element("button", "", "查看静态示例");
  preview.type = "submit";
  preview.value = "preview";
  const compose = element("button", "primary", "带入聊天");
  compose.type = "submit";
  compose.value = "compose";
  actions.append(preview, compose);
  const status = element("p", "task-status");
  status.setAttribute("role", "status");
  form.append(header, fields, result, status, actions);
  let version = 0;
  form.addEventListener("input", () => {
    for (const field of task.fields) form.elements.namedItem(field.name).setCustomValidity("");
    drafts.set(kind, Object.fromEntries(new FormData(form)));
    result.hidden = true;
    status.textContent = "";
    preview.disabled = false;
    version++;
  });
  form.addEventListener("submit", event => {
    event.preventDefault();
    const data = readTask(form, kind);
    const blank = task.fields.find(field => !field.optional && data[field.name] === "");
    const error = blank ? [blank.name, "请填写" + blank.label + "。"] : task.validate?.(data);
    if (error) {
      const field = form.elements.namedItem(error[0]);
      field.setCustomValidity(error[1]);
      field.reportValidity();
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
    if (!document.getElementById("app").hidden) {
      (dialog.returnValue === "compose" ? document.getElementById("input") : opener).focus();
    }
  }, { once: true });
  dialog.showModal();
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
