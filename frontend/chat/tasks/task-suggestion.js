const directories = { city: "stations", station: "stations", area: "hotel_areas", catalog: "places" };
let directoryRequest;

function directory() {
  if (!directoryRequest) {
    directoryRequest = window.api("/chat/task-options").catch(() => {
      directoryRequest = null;
      return {};
    });
  }
  return directoryRequest;
}

function confirmedField(field, value, catalog, prefill) {
  if (value == null || value === "") return null;
  if (field.name === "child_ages") {
    if (!Array.isArray(value) || !value.length || value.length !== prefill.children ||
        !value.every(age => Number.isInteger(age) && age >= 0 && age <= 17)) return null;
    return { value: value.join("、"), label: value.join("、") + " 岁" };
  }
  if (field.type === "number") {
    if (!Number.isInteger(value) || value < field.min || value > field.max) return null;
  } else if (field.type === "select") {
    const option = field.options.find(entry => (entry.value ?? entry) === String(value));
    return option ? { value: String(value), label: option.label ?? option } : null;
  } else if (typeof value !== "string" || value.trim() !== value || value.length > 120) {
    return null;
  } else if (field.type in directories) {
    const rows = catalog[directories[field.type]] || [];
    if (field.type === "city") return rows.some(row => row.city === value) ? { value, label: value } : null;
    const row = rows.find(item => item.id === value && (field.type !== "station" || item.city === prefill[field.cityField]));
    return row ? { value, label: row.label } : null;
  } else if (field.type === "date") {
    const date = new Date(value + "T00:00:00Z");
    const today = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai" }).format(new Date());
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value) || !Number.isFinite(date.getTime()) ||
        date.toISOString().slice(0, 10) !== value || value < today) return null;
  }
  return { value: String(value), label: String(value) };
}

function node(tag, text) {
  const el = document.createElement(tag);
  el.textContent = text;
  return el;
}

export function suggestionCard(task, suggestion, isCurrent, openForm, cancellation) {
  const card = document.createElement("section");
  card.className = "task-result-card task-suggestion";
  const reason = suggestion.reason;
  const visitorReason = typeof reason === "string" && /[\u3400-\u9fff]/.test(reason) &&
    !/(?:[a-z]+_[a-z]+|\b(?:mcp|tool|skill|[es]\d+)\b)/i.test(reason);
  card.append(node("h3", task.title), node("p", visitorReason ? reason : "可以在表单里核对查询条件，确认后再开始查询。"));
  const facts = document.createElement("dl");
  const status = node("p", "");
  status.setAttribute("role", "status");
  const actions = document.createElement("div");
  actions.className = "msg-actions";
  const open = node("button", "打开" + task.title);
  const cancel = node("button", "取消");
  open.className = "primary";
  open.type = cancel.type = "button";
  open.disabled = true;
  actions.append(open, cancel);
  card.append(facts, actions, status);
  const values = {};
  let currentCatalog = {};
  const prefill = suggestion.prefill || {};
  const missing = new Set(Array.isArray(suggestion.missing_inputs) ? suggestion.missing_inputs : []);
  function populate(catalog) {
    currentCatalog = catalog;
    const known = [], needed = [];
    for (const field of task.fields) {
      const pair = !missing.has(field.name) && confirmedField(field, prefill[field.name], catalog, prefill);
      values[field.name] = pair ? pair.value : "";
      if (pair) known.push(field.label + "：" + pair.label);
      else if (!field.optional || missing.has(field.name) || (field.name === "child_ages" && prefill.children > 0)) needed.push(field.label);
    }
    facts.replaceChildren(node("dt", "已确认"), node("dd", known.join("，") || "尚无"),
      node("dt", "待填写"), node("dd", needed.join("、") || "条件已齐，请核对"));
    open.disabled = false;
  }
  if (task.fields.some(field => field.type in directories && prefill[field.name])) {
    directory().then(populate);
  } else {
    populate({});
  }
  open.addEventListener("click", async () => {
    open.disabled = true;
    try {
      if (!await isCurrent()) {
        status.textContent = "旅行条件已更新，请在聊天中重新描述这次查询。";
        return;
      }
      if (actions.isConnected) {
        populate(currentCatalog);
        openForm(open, values);
      }
    } catch {
      status.textContent = "暂时无法核对旅行条件，请稍后重试。";
    } finally {
      open.disabled = false;
    }
  });
  function showCancelled() {
    facts.remove();
    actions.remove();
    status.textContent = "已取消，可以继续聊旅行。";
  }
  if (cancellation.isDismissed()) showCancelled();
  cancel.addEventListener("click", () => {
    cancellation.dismiss();
    showCancelled();
    document.getElementById("input").focus();
  });
  return card;
}
