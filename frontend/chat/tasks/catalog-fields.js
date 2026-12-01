function wrapper(label, input) {
  const node = document.createElement("label");
  node.className = "task-field";
  node.append(label, input);
  return node;
}

function selectOptions(select, rows, placeholder, value) {
  const options = rows.map(row => {
    const option = new Option(row.address ? row.label + " · " + row.address : row.label, row.id);
    option.dataset.label = row.label;
    return option;
  });
  select.replaceChildren(new Option(placeholder, ""), ...options);
  select.value = rows.some(row => row.id === value) ? value : "";
}

export function catalogField(field, options, saved) {
  const select = document.createElement("select");
  select.name = field.name;
  select.required = !field.optional;
  const group = document.createElement("div");
  group.className = "task-field-group";
  if (field.type === "area") {
    selectOptions(select, options.hotel_areas, "请选择入住区域", saved);
    return wrapper(field.label, select);
  }
  if (field.type === "city") {
    const cities = [...new Set(options.stations.map(row => row.city))].map(city => ({id: city, label: city}));
    selectOptions(select, cities, "请选择城市", saved);
    return wrapper(field.label, select);
  }
  if (field.type === "station") {
    selectOptions(select, [], "请先选择城市", "");
    return wrapper(field.label, select);
  }
  const search = document.createElement("input");
  search.type = "search";
  search.placeholder = "按名称或地区搜索";
  const hint = document.createElement("p");
  hint.className = "task-field-hint";
  hint.setAttribute("aria-live", "polite");
  const places = options.places;
  function filter() {
    const term = search.value.trim().toLowerCase();
    const rows = places.filter(row => (row.label + " " + row.address).toLowerCase().includes(term));
    selectOptions(select, rows, rows.length ? "请选择确认的地点" : "无匹配地点，请修改搜索词", select.value || saved);
    saved = "";
    showAddress();
  }
  function showAddress() {
    const point = places.find(row => row.id === select.value);
    hint.textContent = point?.address || "";
  }
  filter();
  search.addEventListener("input", filter);
  select.addEventListener("change", showAddress);
  group.append(wrapper(field.label + "搜索", search), wrapper(field.label, select), hint);
  return group;
}

// Only allow stations present in the directory or verified for the chosen city.
export function bindStation(form, field, options, saved, api) {
  const city = form.elements.namedItem(field.cityField);
  const station = form.elements.namedItem(field.name);
  let request = 0;
  async function update(preferred) {
    const version = ++request;
    const name = city.value;
    const local = options.stations.filter(row => row.city === name);
    selectOptions(station, [], name ? "正在核对车站…" : "请先选择城市", "");
    if (!name) return;
    let rows = local;
    if (api) {
      try {
        const result = await api("/chat/task-stations?city=" + encodeURIComponent(name));
        rows = result.stations.filter(row => row.city === name);
      } catch { /* A catalog station remains a trusted fallback. */ }
    }
    if (version !== request || !form.isConnected) return;
    selectOptions(station, rows, rows.length ? "请选择车站" : "暂无可信候选，请更换城市", preferred);
  }
  city.addEventListener("change", () => update(""));
  update(saved);
}
