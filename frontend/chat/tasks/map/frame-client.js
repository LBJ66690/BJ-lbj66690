export function mapFrame(canvas, status, config, onPick) {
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

  function removeFrame() {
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

  window.addEventListener("message", event => {
    if (!iframe || event.source !== iframe.contentWindow || event.origin !== mapOrigin) return;
    const message = event.data;
    if (!message || typeof message !== "object") return;
    const count = Object.keys(message).length;
    if (count === 1 && message.type === "map-ready" && !configured) {
      configured = true;
      post({type: "map-config", key: access.key, grant: access.grant});
    } else if (count === 1 && message.type === "map-loaded" && configured && !ready) {
      ready = true;
      clearTimeout(timer);
      status.textContent = "高德地图 · 可拖动、滚轮缩放或点击已选标记";
      post(state);
    } else if (count === 1 && message.type === "map-failed") {
      showError();
    } else if (count === 1 && message.type === "marker-failed" && ready) {
      status.textContent = "地点标记暂时无法显示。可以重新加载地图。";
      retry.hidden = false;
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
      const response = await fetch("/api/v2/chat/map-frame", {signal: lifecycle.signal, cache: "no-store"});
      if (!response.ok) throw new Error("Map access unavailable");
      access = await response.json();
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
    update(selection) {
      const serialized = JSON.stringify(selection);
      if (serialized === previousSelection) return;
      previousSelection = serialized;
      const {origin, destination, active_point_id} = selection;
      state = {type: "map-state", revision: state.revision + 1, origin, destination, active_point_id};
      if (ready) post(state);
    },
    destroy() {
      disposed = true;
      lifecycle.abort();
      removeFrame();
      retry.remove();
    },
  };
}
