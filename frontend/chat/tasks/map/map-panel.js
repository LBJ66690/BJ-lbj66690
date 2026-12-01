import { gps, mapView } from "./map-provider.js";

const placeKinds = { poi: "景区参考点", entrance: "景区入口", station: "车站", airport: "机场",
  parking: "停车点", city: "城市", line_direction: "交通方向", hotel: "酒店" };

function kindLabel(point) {
  if (point.kind === "poi" && !gps(point)) return "景区";
  return placeKinds[point.kind] || "地点";
}

export function node(tag, name, text) {
  const el = document.createElement(tag);
  if (name) el.className = name;
  if (text) el.textContent = text;
  return el;
}

function control(label, act) {
  const button = node("button", "", label);
  button.type = "button";
  button.addEventListener("click", act);
  return button;
}

function field(label, input) {
  const box = node("label", "task-field", label);
  box.append(input);
  return box;
}

function options(select, rows, initial) {
  select.add(new Option(initial, ""));
  for (const row of rows) select.add(new Option(row.label, row.id));
}

export function buildMapPanel(fields, opts, saved = {}) {
  const known = opts.map_places || opts.places;
  const points = new Map(known.map(point => [point.id, point]));
  const allowed = new Set(opts.places.map(point => point.id));
  const area = node("section", "map-workspace");
  const canvas = node("div", "map-canvas");
  canvas.setAttribute("aria-label", "贵州地点地图");
  canvas.hidden = true;
  const status = node("p", "map-status");
  status.setAttribute("role", "status");
  const surface = node("div", "map-surface");
  surface.append(canvas, status);
  const search = node("input"); search.type = "search"; search.id = "map-search"; search.placeholder = "输入名称或地址";
  const region = node("select"); region.id = "map-region";
  const kind = node("select"); kind.id = "map-kind";
  options(region, [...new Set(known.map(p => p.region).filter(Boolean))].map(r => ({ id: r, label: r })), "全部地区");
  options(kind, [
    { id: "scenic", label: "景区与入口" }, { id: "station", label: "车站" }, { id: "airport", label: "机场" },
    ...(known.some(p => p.kind === "hotel") ? [{ id: "hotel", label: "酒店" }] : []),
  ], "全部类型");
  const filters = node("div", "map-filters");
  filters.append(field("搜索地点", search), field("地区", region), field("地点类型", kind));
  const list = node("div", "map-places");
  list.setAttribute("role", "group"); list.setAttribute("aria-label", "目录搜索结果");
  const detail = node("p", "map-detail");
  detail.setAttribute("aria-live", "polite");
  const current = node("div", "map-picked");
  const actions = node("div", "map-actions");
  const from = node("select"), to = node("select");
  function endpoint(input, name, title) {
    input.name = name; input.required = true;
    options(input, opts.places, "请选择" + title);
    input.value = saved?.[name] || "";
    return field(title, input);
  }
  const fromBox = endpoint(from, "origin", "起点");
  const toBox = endpoint(to, "destination", "终点");
  const fromInfo = node("small", "map-address"), toInfo = node("small", "map-address");
  fromBox.append(fromInfo); toBox.append(toInfo);
  let active = "", visible = new Set(), map;
  function description(point) {
    return point ? kindLabel(point) + " · " + (point.address || point.region || "地址未收录") : "";
  }
  function update() {
    const point = points.get(active);
    detail.textContent = point ? point.label + " · " + description(point) +
      (allowed.has(active) ? "" : " · 此地点尚无可用于路线查询的目录端点") : "请选择列表中的地点或点击地图标记";
    for (const button of [setFrom, setTo]) button.disabled = !allowed.has(active);
    fromInfo.textContent = description(points.get(from.value));
    toInfo.textContent = description(points.get(to.value));
    for (const button of list.querySelectorAll("button")) {
      button.setAttribute("aria-pressed", String(button.dataset.placeId === active));
    }
    map?.update(active, from.value, to.value, visible);
  }
  function choose(point, moveMap) {
    active = point.id;
    update();
    if (moveMap) map?.focus(point.id);
  }
  function filter() {
    const term = search.value.trim().toLocaleLowerCase();
    const found = known.filter(p => (!region.value || p.region === region.value) &&
      (!kind.value || (kind.value === "scenic" ? ["poi", "entrance"].includes(p.kind) : p.kind === kind.value)) &&
      [p.label, p.address, p.region, ...(p.aliases || [])].some(value => (value || "").toLocaleLowerCase().includes(term)));
    visible = new Set(found.map(p => p.id));
    if (!visible.has(active)) active = "";
    list.replaceChildren();
    for (const point of found) {
      const button = control(point.label, () => choose(point, true));
      button.className = "map-place";
      button.dataset.placeId = point.id;
      button.append(node("small", "", kindLabel(point)));
      list.append(button);
    }
    if (!found.length) list.append(node("p", "map-detail", "没有匹配的目录地点"));
    update();
  }
  function changed() {
    from.dispatchEvent(new Event("input", { bubbles: true }));
    update();
  }
  const setFrom = control("设为起点", () => { from.value = active; changed(); });
  const setTo = control("设为终点", () => { to.value = active; changed(); });
  actions.append(setFrom, setTo);
  current.append(detail, actions);
  const manage = node("div", "map-actions");
  manage.append(control("交换起终点", () => { [from.value, to.value] = [to.value, from.value]; changed(); }),
    control("清空选择", () => { active = ""; from.value = ""; to.value = ""; changed(); }));
  area.append(surface, filters, list, current);
  fields.append(area, fromBox, toBox, manage);
  for (const input of [from, to]) input.addEventListener("change", update);
  search.addEventListener("input", filter);
  region.addEventListener("change", filter);
  kind.addEventListener("change", filter);
  map = mapView(canvas, status, opts.map_config, known, point => choose(point, false));
  filter();
  return () => map.destroy();
}
