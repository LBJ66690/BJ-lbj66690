const byId = id => document.getElementById(id);
const form = byId("composer");
const input = byId("input");
const dock = form.querySelector(".composer-actions");
const tools = document.querySelector(".task-switcher");
const conditions = byId("trip-conditions");
const skill = byId("manual-skill");
const effort = byId("reasoning-effort");

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text) node.textContent = text;
  return node;
}

// Preserve the values consumed by chat, structured forms and map navigation.
form.querySelector(".capability-controls").hidden = true;
tools.querySelector("summary").lastChild.textContent = "工具";
const nav = tools.querySelector("nav");
for (const [value, name] of [["weather", "查天气"], ["export", "导出已保存行程"]]) {
  const button = element("button", "compose-shortcut", name);
  button.type = "button";
  button.addEventListener("click", () => {
    skill.value = value;
    skill.dispatchEvent(new Event("change"));
    tools.open = false;
    input.focus();
  });
  nav.append(button);
}
const chip = element("button", "active-shortcut");
chip.type = "button";
function syncChip() {
  chip.hidden = !skill.value;
  chip.textContent = skill.selectedOptions[0]?.textContent + " ×";
  chip.setAttribute("aria-label", "取消" + skill.selectedOptions[0]?.textContent);
}
chip.addEventListener("click", () => {
  skill.value = "";
  skill.dispatchEvent(new Event("change"));
  input.focus();
});
skill.addEventListener("change", syncChip);
syncChip();
form.insertBefore(chip, input);

const settings = element("details", "effort-picker");
const trigger = element("summary", "", "思考");
const panel = element("div", "effort-panel");
const label = element("label", "", "思考程度");
label.htmlFor = "effort-slider";
const valueText = element("output", "");
valueText.htmlFor = "effort-slider";
const slider = element("input", "");
slider.type = "range";
slider.id = label.htmlFor;
slider.min = "0";
slider.max = String(effort.options.length - 1);
slider.step = "1";
const levels = ["默认", "低", "中", "高", "很高", "最高"];
const scale = element("div", "effort-scale");
scale.setAttribute("aria-hidden", "true");
for (const name of levels) scale.append(element("span", "", name));
function syncEffort() {
  slider.value = String(effort.selectedIndex);
  const level = levels[effort.selectedIndex];
  trigger.textContent = "思考 · " + level;
  slider.setAttribute("aria-valuetext", effort.selectedOptions[0].textContent);
  valueText.value = effort.selectedIndex === 0 ? "跟随本机默认" : level;
}
slider.addEventListener("input", () => {
  effort.selectedIndex = Number(slider.value);
  effort.dispatchEvent(new Event("change"));
});
effort.addEventListener("change", syncEffort);
syncEffort();
panel.append(label, valueText, slider, scale);
settings.append(trigger, panel);

const conditionPanel = element("div", "condition-panel");
conditionPanel.append(byId("trip-conditions-fields"), byId("trip-conditions-status"));
conditions.append(conditionPanel);
dock.prepend(tools, conditions, settings);
const popups = [tools, conditions, settings];
for (const popup of popups) {
  popup.addEventListener("toggle", () => {
    if (popup.open) for (const other of popups) if (other !== popup) other.open = false;
  });
}
document.addEventListener("pointerdown", event => {
  for (const popup of popups) if (!popup.contains(event.target)) popup.open = false;
});
dock.addEventListener("keydown", event => {
  if (event.key !== "Escape") return;
  const popup = popups.find(item => item.open);
  if (popup) {
    popup.open = false;
    popup.querySelector("summary").focus();
  }
});
