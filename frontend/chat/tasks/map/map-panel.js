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

export function buildMapPanel(fields, opts, saved = {}, persistence = null, createMap = null, mapSearch = null) {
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
  let snapshot = persistence?.snapshot;
  const chosen = new Map();
  let recorded = new Map();
  let pending = null, saving = false, conflict = false, disposed = false;
  const saveStatus = node("p", "map-save-status");
  saveStatus.setAttribute("role", "status");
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
  const sides = ["origin", "destination"];

  function pair() {
    return {origin: from.value || null, destination: to.value || null,
      active_point_id: [from.value, to.value].includes(active) && active ? active : null};
  }

  function ids(selection) {
    return {origin: selection?.origin?.point_id || null, destination: selection?.destination?.point_id || null,
      active_point_id: selection?.active_point_id || null};
  }

  function samePair(a, b) {
    return [...sides, "active_point_id"].every(side => (a?.[side] || null) === (b?.[side] || null));
  }

  function externalPoint(point) {
    return point?.source === "amap_poi" || point?.source === "amap_click";
  }

  function details(id) {
    const point = recorded.get(id) || chosen.get(id);
    const row = points.get(id);
    if (!point && !row) return "";
    const coords = point?.coordinate_system ? point : row?.coordinates;
    const coordinates = coords ? " · " + (coords.coordinate_system || coords.system) +
      " " + coords.longitude + ", " + coords.latitude + " · " + (point?.source || "catalog") : "";
    const stale = row || externalPoint(point) ? "" : "地点资料已更新，请重新确认。";
    return [stale, point?.address || description(row)].filter(Boolean).join(" ") + coordinates;
  }

  function pointPayload(id) {
    if (!id) return null;
    const existing = recorded.get(id) || chosen.get(id);
    if (existing?.coordinate_system) {
      const {confirmed_at, ...payload} = existing;
      if (payload.source === "amap_poi") {
        const {point_id, provider_id, label, address, longitude, latitude, coordinate_system, source} = payload;
        return {point_id, provider_id, label, address, longitude, latitude, coordinate_system, source};
      }
      return payload;
    }
    const row = points.get(id);
    return row && {point_id: id, label: row.label, address: row.address,
      longitude: row.coordinates.longitude, latitude: row.coordinates.latitude,
      coordinate_system: row.coordinates.system, source: "catalog"};
  }
  function description(point) {
    return point ? kindLabel(point) + " · " + (point.address || point.region || "地址未收录") : "";
  }
  function mapPoint(id) {
    const point = pointPayload(id);
    if (!point) return null;
    const {point_id, label, longitude, latitude, coordinate_system} = point;
    return {point_id, label, longitude, latitude, coordinate_system};
  }
  function update() {
    const point = points.get(active) || recorded.get(active) || chosen.get(active);
    detail.textContent = point ? (point.label || active) + " · " + details(active) +
      (allowed.has(active) ? "" : " · 此地点尚无可用于路线查询的目录端点") : "请选择列表中的地点或点击地图标记";
    for (const button of [setFrom, setTo]) button.disabled = !allowed.has(active);
    fromInfo.textContent = details(from.value);
    toInfo.textContent = details(to.value);
    if (persistence) {
      saveButton.disabled = saving || conflict || !snapshot || Boolean(pending) ||
        samePair(pair(), ids(snapshot.map_selection)) ||
        [from.value, to.value].some(id => id && !allowed.has(id) && !externalPoint(pointPayload(id)));
      reloadButton.disabled = saving;
      choices.hidden = !pending;
    }
    for (const button of list.querySelectorAll("button")) {
      button.setAttribute("aria-pressed", String(button.dataset.placeId === active));
    }
    if (createMap) map?.update({origin: mapPoint(from.value), destination: mapPoint(to.value),
      active_point_id: pair().active_point_id});
    else map?.update(active, from.value, to.value, visible);
  }
  function choose(point, moveMap) {
    const previous = pair().active_point_id;
    active = point.id;
    if (previous !== pair().active_point_id) changed();
    else update();
    if (moveMap) map?.focus?.(point.id);
  }
  function filter() {
    const term = search.value.trim().toLocaleLowerCase();
    const found = known.filter(p => (!region.value || p.region === region.value) &&
      (!kind.value || (kind.value === "scenic" ? ["poi", "entrance"].includes(p.kind) : p.kind === kind.value)) &&
      [p.label, p.address, p.region, ...(p.aliases || [])].some(value => (value || "").toLocaleLowerCase().includes(term)));
    visible = new Set(found.map(p => p.id));
    if (!visible.has(active) && active !== from.value && active !== to.value) active = "";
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
    if (persistence && !pending) {
      const local = pair();
      const poi = sides.map(side => chosen.get(local[side]) || recorded.get(local[side]))
        .filter(externalPoint);
      persistence.remember(samePair(local, ids(snapshot?.map_selection)) ? null : {...local, poi});
      if (!conflict) saveStatus.textContent = "请保存地点以便下次恢复。";
    }
    from.dispatchEvent(new Event("input", { bubbles: true }));
    update();
  }

  function apply(selection, activeId) {
    for (const [index, input] of [from, to].entries()) {
      const id = selection?.[sides[index]];
      const poi = recorded.get(id) || chosen.get(id);
      if (externalPoint(poi)) addOption(poi);
      if (id && !allowed.has(id) && !Array.from(input.options).some(option => option.value === id)) {
        input.add(new Option(recorded.get(id)?.label || id, id));
      }
      input.value = id || "";
    }
    active = activeId || "";
  }

  function restore(next, local, useFallback = false) {
    snapshot = next;
    const selection = next?.map_selection;
    recorded = new Map(sides.map(side => selection?.[side]).filter(point => point?.point_id)
      .map(point => [point.point_id, point]));
    const remote = ids(selection);
    for (const point of (Array.isArray(local?.poi) ? local.poi.slice(0,2) : [])) {
      if (externalPoint(point) && sides.some(side => local[side] === point.point_id)) chosen.set(point.point_id, point);
    }
    pending = local && !samePair(local, remote) ? local : null;
    apply(useFallback && !pending && !selection?.version ? saved : remote, selection?.active_point_id);
    if (!pending && local) persistence.remember(null);
    conflict = false;
    saveStatus.textContent = pending ? "有未保存的地点草稿。请选择保留草稿或使用服务器记录。" :
      selection?.version ? "已加载保存版本 " + selection.version + "。" :
      next ? "尚无已保存地点。" : "暂时无法读取已保存的地点。";
    update();
  }

  function setBusy(busy) {
    saving = busy;
    manage.inert = area.inert = busy;
    from.disabled = to.disabled = busy;
    persistence.setBusy(busy);
    update();
  }

  async function saveSelection() {
    if (saveButton.disabled) return;
    const local = pair();
    setBusy(true);
    saveStatus.textContent = "正在保存地点…";
    try {
      const result = await persistence.save({origin: pointPayload(local.origin), destination: pointPayload(local.destination),
        active_point_id: local.active_point_id}, snapshot.version);
      if (disposed) return;
      restore(result, local);
      saveStatus.textContent = "地点已保存，版本 " + result.map_selection.version + "。";
      persistence.refreshRouteContext(result.version);
    } catch (error) {
      conflict = error.status === 409 && error.code !== "MAP_SELECTION_BUSY";
      saveStatus.textContent = conflict ? "其他页面已更新，请重新加载。当前地点已保留。" :
        ({403: "会话授权失效，当前地点已保留。", 404: "会话不存在，当前地点已保留。",
          409: "本会话有任务正在运行，结束后可重试保存。",
          422: "地点资料无效，请重新确认地点。"}[error.status] || "保存失败。当前地点已保留，可以重试。");
    } finally {
      if (!disposed) setBusy(false);
    }
  }

  async function reloadSelection() {
    if (saving) return;
    const local = pending || persistence.draftForReload();
    setBusy(true);
    try {
      const next = await persistence.load();
      if (disposed) return;
      restore(next, local);
      persistence.refreshRouteContext(next.version);
    } catch {
      saveStatus.textContent = "重新加载失败，当前地点已保留。";
    } finally {
      if (!disposed) setBusy(false);
    }
  }

  function resolveDraft(keep) {
    const local = pending;
    pending = null;
    if (keep && local) {
      apply(local, local.active_point_id);
      changed();
    } else {
      persistence.remember(null);
      saveStatus.textContent = "已加载服务器记录，版本 " + snapshot.map_selection.version + "。";
      update();
    }
  }
  const setFrom = control("设为起点", () => { from.value = active; changed(); });
  const setTo = control("设为终点", () => { to.value = active; changed(); });
  actions.append(setFrom, setTo);
  current.append(detail, actions);
  const manage = node("div", "map-actions");
  const saveButton = control("保存地点", saveSelection);
  const reloadButton = control("重新加载地点", reloadSelection);
  const choices = node("div", "map-actions");
  choices.append(control("保留草稿", () => resolveDraft(true)),
    control("使用服务器记录", () => resolveDraft(false)));
  if (persistence) manage.append(saveButton, reloadButton, choices, saveStatus);
  manage.append(control("交换起终点", () => { [from.value, to.value] = [to.value, from.value]; changed(); }),
    control("清空选择", () => { active = ""; from.value = ""; to.value = ""; changed(); }));
  const poiInput = node("input");
  poiInput.type = "search";
  poiInput.id = "poi-keyword";
  poiInput.value = mapSearch?.query || "";
  const poiStatus = node("p","poi-status");
  poiStatus.setAttribute("role","status");
  const results = node("div","poi-results");
  const panel = node("section","poi-search");
  let debounce;
  function searchNow() {
    clearTimeout(debounce);
    map?.sendSearchRequest?.(poiInput.value.trim());
  }
  function clearResults() {
    clearTimeout(debounce);
    map?.resetSearch?.();
  }
  poiInput.oninput = () => {
    clearResults();
    if (poiInput.value.trim()) debounce = setTimeout(searchNow,550);
  };
  poiInput.onkeydown = event => {
    if (event.key === "Enter") { event.preventDefault(); searchNow(); }
  };
  panel.append(field("高德地点搜索（贵阳市）",poiInput),control("搜索高德",searchNow),
    control("清空搜索",() => { poiInput.value=""; clearResults(); }),poiStatus,results);
  function addOption(point) {
    for (const input of [from,to]) {
      if (!Array.from(input.options).some(o => o.value === point.point_id))
        input.add(new Option(point.label,point.point_id));
    }
  }
  function setPlace(point, input) {
    if (!snapshot || saving || conflict || pending) return;
    chosen.set(point.point_id, point);
    addOption(point);
    active = input.value = point.point_id;
    if (point.source === "amap_poi") map.selectPlace(active);
    map.cancelClick?.();
    changed();
    saveSelection();
  }
  function displayResults(status, places) {
    poiStatus.textContent = {idle:"",loading:"正在搜索…",empty:"没有找到匹配地点。",error:"高德搜索失败，请重试。",
      timeout:"搜索超时，请重试。",unavailable:"地图尚未就绪，请稍后搜索。",invalid:"请输入 1 至 64 个字符。",
      ok:"找到 " + places.length + " 个地点"}[status];
    results.replaceChildren();
    for (const place of places) {
      const row = node("div","poi-row");
      row.dataset.pointId = place.point_id;
      row.append(control(place.label,() => map.selectPlace(place.point_id)),
        node("small","map-address",[place.address,place.city,place.district,place.poi_type].filter(Boolean).join(" · ")),
        control("设为起点",() => setPlace(place,from)),control("设为终点",() => setPlace(place,to)));
      results.append(row);
    }
  }
  function highlightPlace(id) {
    for (const row of results.children) row.firstChild.setAttribute("aria-pressed",String(row.dataset.pointId === id));
  }

  const clickPanel = node("section","click-panel");
  clickPanel.setAttribute("aria-live","polite");
  function displayClick(click) {
    clickPanel.hidden = !click;
    clickPanel.replaceChildren();
    if (!click) return;
    const {longitude,latitude} = click;
    const address = click.address?.formatted_address;
    const title = address || (click.status === "loading" ? "正在识别地址…" : "暂时无法识别地址，请重新点击地图。");
    clickPanel.append(node("strong","",title), node("small","map-address",
      "GCJ02 · " + longitude.toFixed(6) + ", " + latitude.toFixed(6)));
    if (address) {
      const point = {point_id:"amap:click:" + Math.round(longitude * 1e6) + "_" + Math.round(latitude * 1e6),
        label:address.slice(0,120), address, longitude, latitude, coordinate_system:"GCJ02", source:"amap_click"};
      clickPanel.append(control("设为上车地点",() => setPlace(point,from)),
        control("设为下车地点",() => setPlace(point,to)));
    }
    clickPanel.append(control("取消选择",() => map.cancelClick()));
  }
  clickPanel.hidden = true;
  const controls = node("div", "map-sidebar");
  if (createMap && opts.map_config?.enabled) controls.append(clickPanel,panel);
  controls.append(filters, list, current, fromBox, toBox, manage);
  area.append(surface, controls);
  fields.append(area);
  for (const input of [from, to]) input.addEventListener("change", changed);
  search.addEventListener("input", filter);
  region.addEventListener("change", filter);
  kind.addEventListener("change", filter);
  if (persistence) restore(snapshot, persistence.draft, true);
  if (createMap) {
    map = createMap(canvas, status, opts.map_config, id => choose({id}, false), displayResults, highlightPlace, displayClick, mapSearch?.places);
  } else {
    const markers = known.map(point => {
      const stored = recorded.get(point.id);
      return stored?.coordinate_system
        ? {...point, coordinates: {system: stored.coordinate_system, latitude: stored.latitude, longitude: stored.longitude}}
        : point;
    });
    map = mapView(canvas, status, opts.map_config, markers, point => choose(point, false));
  }
  filter();
  return () => {
    clearTimeout(debounce);
    disposed = true;
    map.destroy();
  };
}
