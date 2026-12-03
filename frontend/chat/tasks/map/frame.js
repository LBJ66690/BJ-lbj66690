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
  return typeof id === "string" && /^(?:[a-zA-Z0-9_-]{1,100}|amap:[A-Za-z0-9]{1,64}|amap:click:-?\d{1,9}_-?\d{1,8})$/.test(id);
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
  map.on("click", pickCoordinate);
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

let clickId = 0, clickMarker, clickTimer, geocoder;

function clearClick() {
  clearTimeout(clickTimer);
  if (clickMarker) map.remove(clickMarker);
  clickMarker = null;
}

function pickCoordinate(event) {
  if (!event.lnglat || event.originalEvent?.target?.closest?.("button,.amap-marker,.amap-toolbar")) return;
  const longitude = Number(event.lnglat.getLng().toFixed(6));
  const latitude = Number(event.lnglat.getLat().toFixed(6));
  const position = [longitude, latitude];
  clearClick();
  const id = ++clickId;
  const pin = document.createElement("button");
  pin.type = "button";
  pin.setAttribute("aria-label", "待确认地点");
  pin.className = "poi-pin click-pin";
  pin.textContent = "选";
  clickMarker = new sdk.Marker({position, content:pin, anchor:"center", bubble:false});
  map.add(clickMarker);
  emit("click-start", {id, longitude, latitude});
  let finished = false;
  function finish(address) {
    if (id !== clickId || !clickMarker || closed || finished) return;
    finished = true;
    clearTimeout(clickTimer);
    emit("click-address", {id, address});
  }
  clickTimer = setTimeout(() => finish(null), 10000);
  sdk.plugin("AMap.Geocoder", () => {
    if (id !== clickId || !clickMarker || finished || closed) return;
    try {
      geocoder ??= new sdk.Geocoder({radius:500, extensions:"base"});
      geocoder.getAddress(position, (status, result) => {
        const geo = result?.regeocode;
        if (status !== "complete" || !geo?.formattedAddress?.trim()) return finish(null);
        const address = {formatted_address:geo.formattedAddress};
        for (const field of ["province","city","district","township"]) {
          const value = geo.addressComponent?.[field];
          address[field] = typeof value === "string" ? value : "";
        }
        finish(address);
      });
    } catch { finish(null); }
  });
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

let searchId = null;
let searchMarkers = [];
let searchTimer;
let placeService;

function clearSearch() {
  clearTimeout(searchTimer);
  searchId = null;
  if (searchMarkers.length) map.remove(searchMarkers.map(entry => entry.marker));
  searchMarkers = [];
}

function normalizePlace(p) {
  const lng = p?.location?.getLng(), lat = p?.location?.getLat();
  if (typeof p?.id !== "string" || !/^[A-Za-z0-9]{1,64}$/.test(p.id) ||
      typeof p.name !== "string" || !p.name.trim() || p.name.length > 120 ||
      !Number.isFinite(lng) || Math.abs(lng) > 180 || !Number.isFinite(lat) || Math.abs(lat) > 90) return null;
  const field = v => typeof v === "string" ? v.slice(0,300) : "";
  return {point_id: "amap:" + p.id, label: p.name, address: field(p.address), longitude: lng,
    latitude: lat, coordinate_system: "GCJ02", source: "amap_poi", provider_id: p.id,
    city: field(p.cityname), district: field(p.adname), poi_type: field(p.type)};
}

function focusPlace(id) {
  const selected = searchMarkers.find(entry => entry.place.point_id === id);
  if (!selected) return;
  for (const entry of searchMarkers) entry.button.setAttribute("aria-pressed", String(entry === selected));
  map.setZoomAndCenter(16, selected.marker.getPosition());
  emit("place-selected", {request_id: searchId, point_id: id});
}

function showSearchMarkers(places) {
  searchMarkers = places.map((place,index) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "poi-pin";
    button.textContent = String(index+1);
    button.setAttribute("aria-label",place.label);
    button.onclick = () => focusPlace(place.point_id);
    const marker = new sdk.Marker({position:[place.longitude,place.latitude],content:button,anchor:"center"});
    return {place,button,marker};
  });
  const pins = searchMarkers.map(entry => entry.marker);
  if (pins.length) {
    map.add(pins);
    map.setFitView(pins,false,[40,40,40,40],16);
  }
}

function searchPlaces(keyword, options) {
  clearSearch();
  const id = options.request_id;
  searchId = id;
  let finished = false;
  function finish(status, places = []) {
    if (finished || closed || searchId !== id) return;
    finished = true;
    clearTimeout(searchTimer);
    showSearchMarkers(places);
    emit("place-search-results", {request_id:id,status,places});
  }
  searchTimer = setTimeout(() => finish("timeout"), 9000);
  sdk.plugin("AMap.PlaceSearch", () => {
    if (finished || closed || searchId !== id) return;
    try {
      placeService ??= new sdk.PlaceSearch({city:options.city,citylimit:true,pageIndex:1,pageSize:10,extensions:"base"});
      placeService.search(keyword,(status,result) => {
        if (status === "no_data") return finish("empty");
        if (status !== "complete" || !Array.isArray(result?.poiList?.pois)) return finish("error");
        const rows = result.poiList.pois.slice(0,10).map(normalizePlace).filter(Boolean);
        const places = [...new Map(rows.map(p=>[p.point_id,p])).values()];
        finish(places.length ? "ok" : "empty", places);
      });
    } catch { finish("error"); }
  });
}

function searchMessage(data) {
  if (!map || typeof data?.request_id !== "string" || !/^[0-9a-f-]{36}$/.test(data.request_id)) return;
  if (data.type === "place-search" && exact(data,["type","request_id","keyword","city"]) &&
      data.city === "贵阳" && typeof data.keyword === "string" && data.keyword.trim() &&
      data.keyword.length <= 64) searchPlaces(data.keyword.trim(),data);
  if (data.type === "place-import" && exact(data,["type","request_id","markers"]) &&
      Array.isArray(data.markers) && data.markers.every(point => point && coordinates(point))) {
    clearSearch();
    searchId = data.request_id;
    showSearchMarkers(data.markers);
  }
  if (data.request_id !== searchId) return;
  if (data.type === "place-clear" && exact(data,["type","request_id"])) clearSearch();
  if (data.type === "place-focus" && exact(data,["type","request_id","point_id"]) && pointId(data.point_id)) focusPlace(data.point_id);
}

window.addEventListener("message", event => {
  if (event.source !== parent || event.origin !== parentOrigin) return;
  const data = event.data;
  if (exact(data, ["type","id"]) && data.type === "click-clear" && data.id === clickId) clearClick();
  searchMessage(data);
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
  clearSearch();
  clearClick();
  lifetime.abort();
  map?.destroy();
}, {once: true});
emit("map-ready");
