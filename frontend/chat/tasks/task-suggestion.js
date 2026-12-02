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

export function suggestionCard(task, suggestion, isCurrent, openForm, controls) {
  const card = document.createElement("section");
  card.className = "task-result-card task-suggestion";
  if (suggestion.suggestion_id) card.dataset.suggestionId = suggestion.suggestion_id;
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
  let available = suggestion.availability || "ready";
  let loaded = false;
  let pending = false;
  let needsInput = true;
  let draftComplete = controls.draftComplete();
  const descriptions = {
    waiting: "等待先选定前一项查询结果。",
    submitted: "已提交，请在聊天中查看查询进度和结果。",
    recorded: "查询条件已保存，尚未执行查询。",
    running: "正在查询。",
    completed: "查询成功，结果已保存到聊天。",
    partial: "部分成功，请在结果中查看仍待核实的信息。",
    failed: "查询失败，详情见本次回复。",
    cancelled: "已取消，可以继续聊旅行。",
    expired: "建议已过期，请在聊天中重新描述这次查询。",
  };
  function update() {
    const current = available === "ready" && suggestion.availability !== "waiting";
    open.disabled = pending || !loaded || !current;
    cancel.disabled = pending || !["ready", "waiting"].includes(available);
    const complete = draftComplete ?? !needsInput;
    card.dataset.taskState = current ? (complete ? "confirm" : "unfilled") : available;
    status.textContent = current ? (complete ? "等待你确认。" : "尚未填写完整。")
      : descriptions[available] || "条件已就绪，请打开最新消息中的表单。";
  }
  card.updateTaskStatus = state => {
    available = state;
    update();
  };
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
    needsInput = needed.length > 0;
    loaded = true;
    update();
  }
  if (task.fields.some(field => field.type in directories && prefill[field.name])) {
    directory().then(populate);
  } else {
    populate({});
  }
  open.addEventListener("click", async () => {
    pending = true;
    update();
    try {
      if (await isCurrent() == null) {
        if (available === "ready") available = "expired";
        return;
      }
      if (actions.isConnected) {
        populate(currentCatalog);
        openForm(open, values, complete => {
          draftComplete = complete;
          update();
        });
      }
    } catch (error) {
      pending = false;
      update();
      status.textContent = error.message || "暂时无法核对旅行条件，请稍后重试。";
      return;
    } finally {
      if (pending) {
        pending = false;
        update();
      }
    }
  });
  if (controls.isDismissed()) card.updateTaskStatus("cancelled");
  cancel.addEventListener("click", async () => {
    pending = true;
    update();
    try {
      await controls.dismiss();
      card.updateTaskStatus("cancelled");
      document.getElementById("input").focus();
    } catch (error) {
      pending = false;
      update();
      status.textContent = error.message || "暂时无法取消，请稍后重试。";
      return;
    }
    pending = false;
    update();
  });
  return card;
}
