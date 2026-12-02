let sdkRequest;

function sdk(config) {
  if (!config?.enabled || !config.browser_key) throw new Error("config");
  const service = new URL(config.service_host, location.origin);
  if (service.origin !== location.origin || service.pathname !== "/_AMapService") throw new Error("config");
  window._AMapSecurityConfig = { serviceHost: service.href };
  if (window.AMap?.Map) return Promise.resolve(window.AMap);
  if (!sdkRequest) {
    sdkRequest = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      const src = new URL("https://webapi.amap.com/maps");
      const callback = "travelAMapReady";
      src.search = new URLSearchParams({ v: "2.0", key: config.browser_key, callback });
      const timeout = setTimeout(fail, 15000);
      function finish() {
        clearTimeout(timeout);
        delete window[callback];
        script.onerror = null;
      }
      function fail() {
        finish();
        script.remove();
        sdkRequest = undefined;
        reject(new Error("sdk"));
      }
      window[callback] = () => {
        if (!window.AMap?.Map) return fail();
        finish();
        resolve(window.AMap);
      };
      script.onerror = fail;
      script.src = src.href;
      document.head.append(script);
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
  function fallback() {
    release();
    canvas.hidden = true;
    status.textContent = route ? "在线底图暂不可用，可查看下方位置示意。" : "在线底图暂不可用，请从地点目录选择起终点。";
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
      const valid = places.filter(point => gps(point) || pointCoordinates(point, "GCJ02"));
      const geometry = coordinatesOfGeometry(route?.geometry);
      const converted = await convert(A, [...valid.map(gps).filter(Boolean), ...(geometry || [])]);
      let gpsIndex = 0;
      const positions = valid.map(point => pointCoordinates(point, "GCJ02") || converted[gpsIndex++]);
      const path = geometry ? converted.slice(gpsIndex) : positions;
      if (disposed) return;
      canvas.hidden = false;
      instance = new A.Map(canvas, { zoom: 7, center: [106.7, 26.6], resizeEnable: true, viewMode: "2D" });
      loadTimer = setTimeout(() => { if (!disposed) fallback(); }, 15000);
      instance.on("complete", () => {
        clearTimeout(loadTimer);
        status.textContent = route ? (geometry ? "供应商返回的路线轨迹" : "虚线为起终点位置示意，不是导航路径。") : "点击地点标记可选择起点或终点。";
      });
      valid.forEach((point, index) => {
        const content = document.createElement("span");
        content.className = "travel-map-pin";
        const marker = new A.Marker({ position: positions[index], content, title: point.label, anchor: "center" });
        if (onPick) marker.on("click", () => onPick(point));
        instance.add(marker);
        markers.set(point.id, { marker, content, label: point.label });
      });
      if (route && valid.length === 2) {
        const line = new A.Polyline({ path,
          strokeColor: "#347a6b", strokeWeight: 4, strokeStyle: geometry ? "solid" : "dashed" });
        instance.add(line);
        instance.setFitView();
      }
      render();
      observer = new ResizeObserver(() => instance?.resize?.());
      observer.observe(canvas);
    } catch {
      if (!disposed) fallback();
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
