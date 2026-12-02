let sdkRequest;
let loaderRequest;
const TIMEOUT = 15000;
// GCJ02 display projection of the catalogue's verified jiaxiu-entry WGS84 point.
const GUIYANG_CENTER = [106.71991060217448, 26.57120299853366];

function deadline(promise, code) {
  let timer;
  const expiry = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error(code)), TIMEOUT);
  });
  return Promise.race([promise, expiry]).finally(() => clearTimeout(timer));
}

function officialLoader() {
  if (!loaderRequest) {
    const script = document.createElement("script");
    script.src = "https://webapi.amap.com/loader.js";
    loaderRequest = deadline(new Promise((resolve, reject) => {
      script.onload = () => window.AMapLoader?.load ? resolve(window.AMapLoader) : reject(new Error("loader"));
      script.onerror = () => reject(new Error("loader"));
      document.head.append(script);
    }), "loader_timeout").catch(error => {
      script.remove();
      loaderRequest = undefined;
      throw error;
    });
  }
  return loaderRequest;
}

function sdk(config) {
  if (!config?.enabled || !config.browser_key || config.api_version !== "2.0") throw new Error("config");
  const service = new URL(config.service_host, location.origin);
  if (service.origin !== location.origin || service.pathname !== "/_AMapService" || service.search || service.hash) {
    throw new Error("config");
  }
  if (!sdkRequest) {
    window._AMapSecurityConfig = {serviceHost: service.href};
    sdkRequest = officialLoader().then(loader => deadline(loader.load({
      key: config.browser_key, version: config.api_version, plugins: ["AMap.Scale", "AMap.ToolBar"],
    }), "sdk_timeout")).catch(error => {
      sdkRequest = undefined;
      if (/INVALID|AUTH|SIGNATURE|USERKEY/i.test(String(error))) throw new Error("auth");
      throw error;
    });
  }
  return sdkRequest;
}

function pointCoordinates(place, system) {
  const value = place?.coordinates;
  if (value?.system !== system) return null;
  const { longitude, latitude } = value;
  return Number.isFinite(latitude) && Math.abs(latitude) <= 90 &&
    Number.isFinite(longitude) && Math.abs(longitude) <= 180 ? [longitude, latitude] : null;
}

export function gps(place) {
  return pointCoordinates(place, "WGS84");
}

async function convert(A, coordinates) {
  const result = [];
  // AMap.convertFrom accepts up to 40 WGS84 coordinate pairs per request.
  for (let i = 0; i < coordinates.length; i += 40) {
    const batch = coordinates.slice(i, i + 40);
    const points = await new Promise((resolve, reject) => {
      const timeout = setTimeout(() => reject(new Error("coordinates")), 12000);
      A.convertFrom(batch, "gps", (status, response) => {
        clearTimeout(timeout);
        if (status === "complete" && response?.locations?.length === batch.length) resolve(response.locations);
        else reject(new Error("coordinates"));
      });
    });
    result.push(...points);
  }
  return result;
}

export function coordinatesOfGeometry(geometry) {
  const coords = geometry?.coordinates;
  if (geometry?.type !== "LineString" || !Array.isArray(coords) || coords.length < 2) return null;
  return coords.every(p => Array.isArray(p) && p.length === 2 && Number.isFinite(p[0]) &&
    Math.abs(p[0]) <= 180 && Number.isFinite(p[1]) && Math.abs(p[1]) <= 90) ? coords : null;
}

// Markers always represent known POIs. Neither the viewport centre nor an arbitrary
// click is a route endpoint. Pass a route only after an accepted backend observation.
export function mapView(canvas, status, config, places, onPick, route = null) {
  let disposed = false, instance, observer, loadTimer;
  let active = "", origin = "", destination = "", shown;
  const markers = new Map();
  const render = () => {
    for (const [id, { marker, content, label }] of markers) {
      content.classList.toggle("is-active", id === active);
      const side = id === origin ? "起" : id === destination ? "终" : "";
      content.classList.toggle("endpoint", Boolean(side));
      content.textContent = side || "●";
      marker.setTitle((side ? side + "点 · " : "") + label);
      if (!shown || shown.has(id) || side) marker.show();
      else marker.hide();
    }
  };
  function release() {
    clearTimeout(loadTimer);
    observer?.disconnect();
    if (instance) {
      instance.destroy();
      instance = null;
    }
    markers.clear();
  }
  function fallback(code) {
    release();
    canvas.hidden = true;
    const reason = {config: "高德地图配置无效", loader: "高德加载器请求失败", loader_timeout: "高德加载器超时",
      sdk_timeout: "高德 SDK 超时", auth: "高德地图鉴权失败", map_timeout: "高德底图初始化超时",
      size: "地图容器尺寸无效"}[code];
    status.textContent = (reason ? reason + "，" : "") +
      (route ? "在线底图暂不可用，可查看下方位置示意。" : "在线底图暂不可用，请从地点目录选择起终点。");
  }
  async function start() {
    if (!config?.enabled) {
      canvas.hidden = true;
      status.textContent = "未配置高德网页地图，可使用地点目录和路线查询。";
      return;
    }
    status.textContent = "正在加载高德地图…";
    try {
      const A = await sdk(config);
      if (disposed) return;
      canvas.hidden = false;
      await new Promise(resolve => requestAnimationFrame(resolve));
      if (disposed) return;
      if (!canvas.isConnected || !canvas.clientWidth || !canvas.clientHeight) throw new Error("size");
      instance = new A.Map(canvas, {zoom: 12, center: GUIYANG_CENTER, resizeEnable: true,
        viewMode: "2D", dragEnable: true, scrollWheel: true});
      if (!route) {
        instance.addControl(new A.Scale());
        instance.addControl(new A.ToolBar());
      }
      const resize = () => instance?.resize?.();
      observer = new ResizeObserver(resize);
      observer.observe(canvas);
      resize();
      loadTimer = setTimeout(() => { if (!disposed) fallback("map_timeout"); }, TIMEOUT);
      let loaded = false, markerError = false;
      const updateStatus = () => {
        if (!loaded) return;
        status.textContent = markerError ? "底图已加载，部分目录地点坐标暂不可用。" :
          route ? (route.geometry ? "供应商返回的路线轨迹" : "虚线为起终点位置示意，不是导航路径。") :
          "点击地点标记可选择起点或终点。";
      };
      instance.on("complete", () => {
        clearTimeout(loadTimer);
        loaded = true;
        updateStatus();
      });
      const valid = places.filter(point => gps(point) || pointCoordinates(point, "GCJ02"));
      const geometry = coordinatesOfGeometry(route?.geometry);
      const converted = await convert(A, [...valid.map(gps).filter(Boolean), ...(geometry || [])]).catch(() => {
        markerError = true;
        updateStatus();
        return [];
      });
      let gpsIndex = 0;
      const positions = valid.map(point => pointCoordinates(point, "GCJ02") || converted[gpsIndex++]);
      const path = geometry ? converted.slice(gpsIndex) : positions;
      if (disposed || !instance) return;
      valid.forEach((point, index) => {
        if (!positions[index]) return;
        const content = document.createElement("span");
        content.className = "travel-map-pin";
        const marker = new A.Marker({ position: positions[index], content, title: point.label, anchor: "center" });
        if (onPick) marker.on("click", () => onPick(point));
        instance.add(marker);
        markers.set(point.id, { marker, content, label: point.label });
      });
      if (route && !markerError && valid.length === 2) {
        const line = new A.Polyline({ path,
          strokeColor: "#347a6b", strokeWeight: 4, strokeStyle: geometry ? "solid" : "dashed" });
        instance.add(line);
        instance.setFitView();
      }
      render();
    } catch (error) {
      if (!disposed) fallback(error?.message);
    }
  }
  start();
  return {
    update(selected, from, to, visible) {
      active = selected; origin = from; destination = to; shown = visible;
      render();
    },
    focus(id) {
      const pin = markers.get(id);
      if (pin) instance?.setZoomAndCenter(14, pin.marker.getPosition());
    },
    destroy() { disposed = true; release(); },
  };
}
