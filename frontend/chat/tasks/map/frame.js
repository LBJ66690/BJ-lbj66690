const parentOrigin = `http://127.0.0.1:${location.port}`;
const root = document.getElementById("map");
const lifetime = new AbortController();
const markerCache = new Map();
const endpoints = ["origin", "destination"];
let map, sdk, initialized = false, closed = false, revision = 0, visibleKey = "";
let markers = [];

function exact(data, fields) {
  return data && typeof data === "object" && Object.keys(data).length === fields.length &&
    fields.every(key => Object.hasOwn(data, key));
}

function pointId(id) {
  return typeof id === "string" && /^[a-zA-Z0-9_-]{1,100}$/.test(id);
}

function coordinates(point) {
  return point === null || (exact(point, ["point_id", "label", "longitude", "latitude", "coordinate_system"]) &&
    pointId(point.point_id) && typeof point.label === "string" && point.label.length <= 160 &&
    Number.isFinite(point.longitude) && Math.abs(point.longitude) <= 180 &&
    Number.isFinite(point.latitude) && Math.abs(point.latitude) <= 90 &&
    ["WGS84", "GCJ02"].includes(point.coordinate_system));
}

function emit(type, extra = {}) {
  parent.postMessage({type, ...extra}, parentOrigin);
}

function startLoader() {
  const script = document.createElement("script");
  script.src = "https://webapi.amap.com/loader.js";
  return new Promise((resolve, reject) => {
    script.addEventListener("load", resolve, {once: true});
    script.addEventListener("error", reject, {once: true});
    document.head.append(script);
  });
}

async function initialize(key, grant) {
  window.forbidenWebGL = true;
  window._AMapSecurityConfig = {serviceHost: `${location.origin}/${grant}/_AMapService`};
  await startLoader();
  sdk = await window.AMapLoader.load({key, version: "2.0", plugins: ["AMap.Scale", "AMap.ToolBar"]});
  if (closed) return;
  map = new sdk.Map(root, {center: [106.704, 26.610], zoom: 14, viewMode: "2D", resizeEnable: true,
    dragEnable: true, scrollWheel: false});
  map.on("complete", () => emit("map-loaded"));
  map.addControl(new sdk.Scale());
  map.addControl(new sdk.ToolBar());

  // Raster SDK wheel classification sometimes leaves the initial camera invalid.
  // Keep native input and use the public zoom controls for one step per wheel interval.
  let lastWheel = -Infinity;
  root.addEventListener("wheel", event => {
    if (event.ctrlKey || event.deltaY === 0) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (event.timeStamp - lastWheel < 90) return;
    lastWheel = event.timeStamp;
    if (event.deltaY < 0) map.zoomIn();
    else map.zoomOut();
  }, {capture: true, passive: false, signal: lifetime.signal});
}

function convert(point) {
  const position = [point.longitude, point.latitude];
  if (point.coordinate_system === "GCJ02") return position;
  const key = position.join(",");
  if (markerCache.has(key)) return markerCache.get(key);
  const pending = new Promise((resolve, reject) => {
    const timer = setTimeout(reject, 7000);
    sdk.convertFrom([position], "gps", (status, result) => {
      clearTimeout(timer);
      if (status === "complete" && result?.locations?.length === 1) resolve(result.locations[0]);
      else reject();
    });
  });
  markerCache.set(key, pending);
  pending.catch(() => markerCache.delete(key));
  return pending;
}

async function render(state) {
  const data = endpoints.map(side => [side, state[side]]).filter(([, point]) => point);
  const key = JSON.stringify(data);
  if (key !== visibleKey && markers.length) {
    map.remove(markers);
    markers = [];
  }
  const positions = await Promise.all(data.map(([, point]) => convert(point)));
  if (closed || state.revision !== revision) return;
  if (markers.length) map.remove(markers);
  markers = data.map(([side, point], index) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `map-pin ${side}`;
    button.textContent = side === "origin" ? "起" : "终";
    button.setAttribute("aria-label", `${side === "origin" ? "起点" : "终点"} ${point.label}`);
    button.setAttribute("aria-pressed", String(point.point_id === state.active_point_id));
    button.addEventListener("click", () => emit("marker-click", {point_id: point.point_id, revision: state.revision}));
    return new sdk.Marker({position: positions[index], content: button, anchor: "center"});
  });
  if (markers.length) map.add(markers);
  if (key !== visibleKey) {
    if (markers.length === 1) map.setCenter(positions[0]);
    else if (markers.length > 1) map.setFitView(markers, false, [44, 44, 44, 44], 15);
    visibleKey = key;
  }
}

window.addEventListener("message", event => {
  if (event.source !== parent || event.origin !== parentOrigin) return;
  const data = event.data;
  if (!initialized && exact(data, ["type", "key", "grant"]) && data.type === "map-config" &&
      typeof data.key === "string" && /^[a-zA-Z0-9]{1,64}$/.test(data.key) &&
      typeof data.grant === "string" && /^[0-9]{1,16}\.[0-9a-f]{32}\.[0-9a-f]{64}$/.test(data.grant)) {
    initialized = true;
    initialize(data.key, data.grant).catch(() => emit("map-failed"));
  } else if (map && exact(data, ["type", "revision", "origin", "destination", "active_point_id"]) &&
      data.type === "map-state" && Number.isSafeInteger(data.revision) && data.revision > revision &&
      endpoints.every(side => coordinates(data[side])) &&
      (data.active_point_id === null || endpoints.some(side => data[side]?.point_id === data.active_point_id)) &&
      new TextEncoder().encode(JSON.stringify(data)).length <= 2048) {
    revision = data.revision;
    render(data).catch(() => { if (revision === data.revision) emit("marker-failed"); });
  }
}, {signal: lifetime.signal});

window.addEventListener("pagehide", () => {
  closed = true;
  lifetime.abort();
  map?.destroy();
}, {once: true});
emit("map-ready");
