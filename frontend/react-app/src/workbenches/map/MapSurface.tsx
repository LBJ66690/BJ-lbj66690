import { useEffect, useRef, useState } from "react";
import { mapFrame, type MapFrame } from "../../../../chat/tasks/map/frame-client.js";
import type { Api } from "../../api/client";
import { clickedPoint, markers, SIDE_LABEL, SIDES, type MapSearch, type MapSearchPlace,
  type Options, type Point, type Route, type Selection, type Side } from "./mapData";

type Props = {
  api: Api; config: Options["map_config"]; initialSearch: MapSearch | null;
  selection: Selection; geometry: Route["geometry"]; busy: boolean;
  onPick: (id: string) => void; onChoose: (side: Side, point: Point) => void;
};

const searchLabels: Record<string, string> = {
  idle: "", loading: "正在搜索高德地点…", empty: "没有找到匹配地点。", error: "高德搜索失败，请重试。",
  timeout: "搜索超时，请重试。", unavailable: "地图尚未就绪，请稍后搜索。", invalid: "请输入 1 至 64 个字符。",
};

export function MapSurface({ api, config, initialSearch, selection, geometry, busy, onPick, onChoose }: Props) {
  const host = useRef<HTMLDivElement>(null);
  const frame = useRef<MapFrame | undefined>(undefined);
  const pick = useRef(onPick);
  pick.current = onPick;
  const [keyword, setKeyword] = useState(initialSearch?.query ?? "");
  const [places, setPlaces] = useState<MapSearchPlace[]>(initialSearch?.places ?? []);
  const [status, setStatus] = useState(initialSearch?.places.length ? "ok" : "idle");
  const [selected, setSelected] = useState<string>();
  const [click, setClick] = useState<Parameters<Parameters<typeof mapFrame>[6]>[0]>(null);
  const [searchOpen, setSearchOpen] = useState(Boolean(initialSearch?.places.length));

  useEffect(() => {
    const area = host.current;
    if (!area) return;
    const canvas = document.createElement("div");
    canvas.className = "map-react-canvas";
    canvas.setAttribute("aria-label", "贵州地点地图");
    canvas.hidden = true;
    const feedback = document.createElement("p");
    feedback.className = "map-react-provider-status";
    feedback.setAttribute("role", "status");
    area.append(canvas, feedback);
    let live = true;
    frame.current = mapFrame(canvas, feedback, config, id => { if (live) pick.current(id); }, (state, rows) => {
      if (!live) return;
      // The verified search imported from chat remains usable if the map fails before loading.
      if (state === "idle" && initialSearch?.places.length) return;
      setStatus(state);
      setPlaces(rows);
      setSelected(undefined);
    }, id => { if (live) setSelected(id); }, point => { if (live) setClick(point); }, initialSearch?.places,
    signal => api("/chat/map-frame", { signal }));
    return () => {
      live = false;
      frame.current?.destroy();
      frame.current = undefined;
      canvas.remove();
      feedback.remove();
    };
  }, [api, config, initialSearch]);

  useEffect(() => { frame.current?.update(markers(selection), geometry); }, [selection, geometry, api, config, initialSearch]);

  const precise = click ? clickedPoint({ ...click, coordinate_system: "GCJ02" }) : null;
  return <section className="map-react-surface" aria-label="在线地图">
    <div ref={host} className="map-react-provider" />
    {click && <div className="map-react-click" aria-live="polite">
      <strong>{precise?.address ?? (click.status === "loading" ? "正在识别地址…" : "暂时无法识别地址，请重新点击地图。")}</strong>
      <small>GCJ02 · {click.longitude.toFixed(6)}, {click.latitude.toFixed(6)}</small>
      <div className="map-react-actions">
        {precise && SIDES.map(side => <button type="button" disabled={busy} key={side} onClick={() => {
          onChoose(side, precise);
          frame.current?.cancelClick?.();
        }}>设为{SIDE_LABEL[side]}</button>)}
        <button type="button" onClick={() => frame.current?.cancelClick?.()}>取消选择</button>
      </div>
    </div>}
    {(config?.enabled || initialSearch?.places.length) ? <details className="map-react-provider-search" open={searchOpen}
      onToggle={event => setSearchOpen(event.currentTarget.open)}>
      <summary>高德地点搜索（贵阳市）</summary>
      {config?.enabled && <form onSubmit={event => { event.preventDefault(); frame.current?.sendSearchRequest?.(keyword.trim()); }}>
        <label>搜索高德地点<input type="search" maxLength={64} value={keyword} onChange={event => setKeyword(event.target.value)} /></label>
        <button type="submit" disabled={!keyword.trim()}>搜索高德</button>
      </form>}
      <p role="status">{status === "ok" ? `找到 ${places.length} 个地点` : searchLabels[status]}</p>
      {places.length > 0 && <ul className="map-react-places">
        {places.map(place => <li key={place.point_id}>
          <button className="map-react-place-name" type="button" aria-pressed={place.point_id === selected}
            onClick={() => frame.current?.selectPlace?.(place.point_id)}>{place.label}</button>
          <small>{[place.address, place.city, place.district, place.poi_type].filter(Boolean).join(" · ")}</small>
          <div className="map-react-actions">{SIDES.map(side => <button type="button" disabled={busy} key={side}
            onClick={() => { frame.current?.selectPlace?.(place.point_id); onChoose(side, place); }}>设为{SIDE_LABEL[side]}</button>)}</div>
        </li>)}
      </ul>}
    </details> : null}
  </section>;
}
