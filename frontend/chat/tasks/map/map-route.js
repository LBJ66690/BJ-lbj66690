import { coordinatesOfGeometry, gps, mapView } from "./map-provider.js";
import { node } from "./map-panel.js";

function svg(tag, attrs) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, String(value));
  return el;
}

function positionDiagram(origin, destination, shape) {
  const line = shape || [origin, destination];
  const all = [...line, origin, destination];
  const mid = (origin[1] + destination[1]) * Math.PI / 360;
  const projected = all.map(([lon, lat]) => [(lon-origin[0])*Math.cos(mid), origin[1]-lat]);
  const xs = projected.map(p => p[0]), ys = projected.map(p => p[1]);
  const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
  const scale = Math.min(250 / (maxX-minX || 1e-6), 98 / (maxY-minY || 1e-6));
  const points = projected.map(([x, y]) => [155 + (x - (minX+maxX)/2)*scale, 68 + (y - (minY+maxY)/2)*scale]);
  const chart = svg("svg", { viewBox: "0 0 310 136", class: "map-diagram", role:"img",
    "aria-label": shape ? "后端路线几何示意，北向上" : "起终点相对位置示意，北向上，不是导航路径" });
  chart.append(svg("polyline", { points: points.slice(0,-2).map(p => p.join(",")).join(" "), fill:"none",
    stroke:"#37786c", "stroke-width":3, "stroke-dasharray": shape ? "none" : "5 5" }));
  points.slice(-2).forEach(([x,y], i) => {
    chart.append(svg("circle", { cx:x, cy:y, r:10, fill:i ? "#81653f" : "#285947" }));
    const label = svg("text", { x, y:y+4, "text-anchor":"middle", fill:"white", "font-size":11 });
    label.textContent = i ? "终" : "起"; chart.append(label);
  });
  return chart;
}

export function routeMap(panel, route) {
  const start = gps(route?.origin), end = gps(route?.destination);
  if (!start || !end) return;
  const details = node("details", "map-result");
  const summary = node("summary", "", "查看路线位置");
  const shape = coordinatesOfGeometry(route.geometry);
  const diagram = node("figure", "map-figure");
  diagram.append(positionDiagram(start, end, shape), node("figcaption", "",
    shape ? "后端路线轨迹 · 北向上" : "起终点位置示意 · 北向上 · 虚线不是导航路径"));
  const canvas = node("div", "map-canvas");
  canvas.hidden = true;
  const status = node("p", "map-status");
  details.append(summary, diagram, canvas, status);
  panel.append(details);
  let map, observer, version = 0;
  function close() {
    version++;
    observer?.disconnect();
    map?.destroy();
    map = null;
    canvas.hidden = true;
    status.textContent = "";
  }
  details.addEventListener("toggle", async () => {
    close();
    if (!details.open) return;
    const opened = version;
    try {
      const opts = await window.api("/chat/task-options");
      if (!details.isConnected || !details.open || version !== opened) return;
      map = mapView(canvas, status, opts.map_config, [route.origin, route.destination], null, route);
      map.update("", route.origin.id, route.destination.id);
      observer = new MutationObserver(() => { if (!details.isConnected) close(); });
      observer.observe(document.getElementById("log"), {childList:true, subtree:true});
    } catch {
      if (details.open && version === opened) status.textContent = "在线底图配置暂不可用。";
    }
  });
}
