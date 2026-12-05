export function mapFrame(canvas, status, config, onPick, onResults, onSelected, onClick, initialPlaces = [], loadAccess = null) {
  if (!config?.enabled) {
    status.textContent = "未配置高德网页地图。仍可使用地点目录。";
    return {update() {}, destroy() {}};
  }

  const mapOrigin = `http://localhost:${location.port}`;
  const lifecycle = new AbortController();
  const retry = document.createElement("button");
  retry.type = "button";
  retry.textContent = "重新加载地图";
  retry.hidden = true;
  status.after(retry);
  let iframe, timer, access, ready = false, configured = false, disposed = false;
  let previousSelection = "";
  let state = {type: "map-state", revision: 0, origin: null, destination: null, active_point_id: null};
  let route = null;

  let requestId, awaiting = false, places = [];
  function clearResults() {
    if (ready && requestId) post({type:"place-clear",request_id:requestId});
    requestId = null;
    awaiting = false;
    places = [];
    onResults?.("idle", places);
  }
  function resetSearch() {
    initialPlaces = [];
    clearResults();
  }
  function sendSearchRequest(keyword) {
    resetSearch();
    if (!ready) return onResults?.("unavailable", []);
    if (!keyword || keyword.length > 64) return onResults?.("invalid", []);
    requestId = crypto.randomUUID();
    awaiting = true;
    post({type:"place-search", request_id:requestId, keyword, city:"贵阳"});
    onResults?.("loading", []);
  }
  function selectPlace(id) {
    if (places.some(p => p.point_id === id)) post({type:"place-focus",request_id:requestId,point_id:id});
  }
  function validPlace(p) {
    if (!p || Object.keys(p).length !== 11 || typeof p.provider_id !== "string" ||
        !/^[A-Za-z0-9]{1,64}$/.test(p.provider_id) || p.point_id !== "amap:" + p.provider_id ||
        p.coordinate_system !== "GCJ02" || p.source !== "amap_poi" ||
        typeof p.label !== "string" || !p.label.trim() || p.label.length > 120) return false;
    return Number.isFinite(p.longitude) && Math.abs(p.longitude) <= 180 &&
      Number.isFinite(p.latitude) && Math.abs(p.latitude) <= 90 &&
      ["address","city","district","poi_type"].every(k => typeof p[k] === "string" && p[k].length <= 300);
  }
  function handlePlaceResults(msg) {
    if (!awaiting || Object.keys(msg).length !== 4 || !Array.isArray(msg.places) || msg.places.length > 10 ||
        !["ok","empty","timeout","error"].includes(msg.status) || (msg.status === "ok") !== Boolean(msg.places.length) ||
        !msg.places.every(validPlace) || new Set(msg.places.map(p => p.point_id)).size !== msg.places.length ||
        new TextEncoder().encode(JSON.stringify(msg)).length > 65536) return;
    awaiting = false;
    places = msg.places;
    onResults?.(msg.status,places);
  }

  let click = null, lastClick = 0;
  function cancelClick() {
    if (click && ready) post({type:"click-clear", id:click.id});
    click = null;
    onClick?.(null);
  }

  function handleClick(message) {
    if (!Number.isSafeInteger(message.id)) return;
    if (message.type === "click-start" && message.id > lastClick && Object.keys(message).length === 4 &&
        Number.isFinite(message.longitude) && Math.abs(message.longitude) <= 180 &&
        Number.isFinite(message.latitude) && Math.abs(message.latitude) <= 90) {
      lastClick = message.id;
      click = {id:lastClick, longitude:message.longitude, latitude:message.latitude, status:"loading"};
    } else if (message.type === "click-address" && click?.id === message.id && click.status === "loading" &&
               Object.keys(message).length === 3) {
      const address = message.address;
      if (address !== null && (!address || Object.keys(address).length !== 5 ||
          !["formatted_address","province","city","district","township"].every(k =>
            typeof address[k] === "string" && address[k].length <= 300) || !address.formatted_address.trim())) return;
      click = {...click, address, status:address ? "ready" : "failed"};
    } else return;
    onClick?.(click);
  }

  function removeFrame() {
    cancelClick();
    lastClick = 0;
    clearResults();
    clearTimeout(timer);
    ready = configured = false;
    iframe?.remove();
    iframe = null;
  }

  function showError() {
    removeFrame();
    canvas.hidden = true;
    status.textContent = "地图暂时无法加载。可继续选择地点，或重新加载地图。";
    retry.hidden = false;
  }

  function post(message) {
    iframe?.contentWindow?.postMessage(message, mapOrigin);
  }

  function postRoute() {
    post({type:"map-route", revision:state.revision, coordinates:route});
  }

  window.addEventListener("message", event => {
    if (!iframe || event.source !== iframe.contentWindow || event.origin !== mapOrigin) return;
    const message = event.data;
    if (!message || typeof message !== "object") return;
    if (ready && (message.type === "click-start" || message.type === "click-address")) {
      handleClick(message);
      return;
    }
    if (ready && requestId && message.request_id === requestId) {
      if (message.type === "place-search-results") handlePlaceResults(message);
      if (message.type === "place-selected" && Object.keys(message).length === 3 &&
          places.some(p => p.point_id === message.point_id)) onSelected?.(message.point_id);
      return;
    }
    const count = Object.keys(message).length;
    if (count === 1 && message.type === "map-ready" && !configured) {
      configured = true;
      post({type: "map-config", key: access.key, grant: access.grant});
    } else if (count === 1 && message.type === "map-loaded" && configured && !ready) {
      ready = true;
      clearTimeout(timer);
      status.textContent = "高德地图 · 可拖动、滚轮缩放，点击地图选择上下车位置";
      post(state);
      if (route) postRoute();
      if (initialPlaces.length) {
        requestId = crypto.randomUUID();
        places = initialPlaces;
        const markers = places.map(({point_id, label, longitude, latitude, coordinate_system}) =>
          ({point_id, label, longitude, latitude, coordinate_system}));
        post({type:"place-import", request_id:requestId, markers});
        onResults?.("ok", places);
      }
    } else if (count === 1 && message.type === "map-failed") {
      showError();
    } else if (count === 1 && message.type === "marker-failed" && ready) {
      status.textContent = "地点标记暂时无法显示。可以重新加载地图。";
      retry.hidden = false;
    } else if (count === 1 && message.type === "route-failed" && ready) {
      status.textContent = "路线轨迹暂时无法显示。可查看已取得的距离和估时。";
    } else if (ready && count === 3 && message.type === "marker-click" &&
        message.revision === state.revision && typeof message.point_id === "string" &&
        message.point_id.length <= 100 && [state.origin?.point_id, state.destination?.point_id].includes(message.point_id)) {
      onPick(message.point_id);
    }
  }, {signal: lifecycle.signal});

  async function load() {
    if (disposed) return;
    removeFrame();
    retry.hidden = true;
    status.textContent = "正在加载高德地图…";
    try {
      if (loadAccess) access = await loadAccess(lifecycle.signal);
      else {
        const response = await fetch("/api/v2/chat/map-frame", {signal: lifecycle.signal, cache: "no-store"});
        if (!response.ok) throw new Error("Map access unavailable");
        access = await response.json();
      }
      if (disposed) return;
      iframe = document.createElement("iframe");
      iframe.title = "高德旅行地图";
      iframe.sandbox = "allow-scripts allow-same-origin";
      iframe.referrerPolicy = "no-referrer";
      iframe.src = `${mapOrigin}/map-frame`;
      canvas.replaceChildren(iframe);
      canvas.hidden = false;
      timer = setTimeout(showError, 18000);
    } catch {
      if (!disposed) showError();
    }
  }

  retry.addEventListener("click", load, {signal: lifecycle.signal});
  load();
  return {
    sendSearchRequest, resetSearch, selectPlace, cancelClick,
    update(selection, coordinates = null) {
      const serialized = JSON.stringify(selection);
      const selectionChanged = serialized !== previousSelection;
      const routeChanged = route !== coordinates;
      route = coordinates;
      if (selectionChanged) {
        previousSelection = serialized;
        const {origin, destination, active_point_id} = selection;
        state = {type: "map-state", revision: state.revision + 1, origin, destination, active_point_id};
      }
      if (ready) {
        if (selectionChanged) post(state);
        if (routeChanged || (route && selectionChanged)) postRoute();
      }
    },
    destroy() {
      disposed = true;
      lifecycle.abort();
      removeFrame();
      retry.remove();
    },
  };
}
