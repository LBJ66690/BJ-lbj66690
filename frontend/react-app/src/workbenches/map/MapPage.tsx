import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, describeError, segment } from "../../api/client";
import type { Page, Run, TripRef } from "../../api/types";
import { useSession } from "../../app/AuthBoundary";
import type { ResultTarget } from "../navigation";
import { useWorkbenchDraft } from "../useWorkbenchDraft";
import { useWorkbenchRun } from "../useWorkbenchRun";
import { MapSurface } from "./MapSurface";
import { catalogPoint, distinctPoints, EMPTY, MODES, object, readRoute, sameSelection,
  sameTrip, selectionPayload, SIDE_LABEL, SIDES, type MapSearch, type Mode, type Options, type Place, type Point,
  type RouteParams, type Selection, type Side, type Snapshot } from "./mapData";
import "./map.css";

type Props = {
  conversationId: string; returnHref: string; onUseInChat?: (text: string, target?: ResultTarget) => void;
  suggestionId?: string; suggestionRunId?: string; mapSearchRunId?: string; trip?: TripRef;
};
type Draft = {
  scope?: number; selection?: Selection; terms?: Partial<Record<Side, string>>; mode?: Mode;
  baseVersion?: number; suppressRoute?: boolean; request?: { id: string; parameters: RouteParams };
};
type Loaded = { snapshot: Snapshot; options: Options; search: MapSearch | null; suggestion?: Record<string, unknown> };
type MapSnapshot = Snapshot & { suggestion_states?: Record<string, string> };

const placeType: Record<string, string> = {
  entrance: "景区入口", poi: "景点", station: "车站", airport: "机场", hotel: "酒店", parking: "停车点", city: "城市",
};

function Endpoint({ side, label, point, term, places, allowed, onSearch, onChoose, onClear }: {
  side: Side; label?: string; point: Point | null; term: string; places: Place[]; allowed: Set<string>;
  onSearch: (value: string) => void; onChoose: (point: Point) => void; onClear: () => void;
}) {
  const [open, setOpen] = useState(!point);
  const needle = term.trim().toLocaleLowerCase();
  const found = places.filter(place => [place.label, place.address, place.region, ...(place.aliases ?? [])]
    .some(value => value?.toLocaleLowerCase().includes(needle)));
  const title = SIDE_LABEL[side];
  const searching = open || !point;
  return <section className="map-react-endpoint">
    <h2>{title}</h2>
    {point && <div className="map-react-point">
      <span className={`map-react-pin map-react-pin-${side}`} aria-hidden="true">{title[0]}</span>
      <div><strong>{point.label}</strong><small>{point.address}</small>
        <details className="map-react-coordinates"><summary>{point.source === "catalog" ? "目录坐标" : "高德坐标"}</summary>
          <small>{point.coordinate_system} · {point.longitude.toFixed(6)}, {point.latitude.toFixed(6)}</small>
        </details>
      </div>
      <button type="button" aria-label={searching ? `完成编辑${title}` : `更换${title}`}
        onClick={() => setOpen(value => !value)}>{searching ? "完成" : "更换"}</button>
    </div>}
    {searching && <div className="map-react-endpoint-search">
      <label>搜索{title}<input type="search" autoComplete="off" placeholder={label ?? "名称、入口或地址"}
        value={term} onChange={event => onSearch(event.target.value)} /></label>
      {point && <button type="button" aria-label={`清除${title}`} onClick={onClear}>清除</button>}
    </div>}
    {searching && term.trim() && <div className="map-react-endpoint-results">
      <ul className="map-react-places" aria-label={`${title}候选`}>
        {found.slice(0, 8).map(place => {
          const candidate = allowed.has(place.id) ? catalogPoint(place) : null;
          return <li key={place.id}>
            <button type="button" className="map-react-place-name" disabled={!candidate}
              onClick={() => { if (candidate) { onChoose(candidate); setOpen(false); } }}>
              {place.label}
            </button>
            <small>{[placeType[place.kind ?? ""], place.address].filter(Boolean).join(" · ")}</small>
            {!candidate && <small>此地点暂无可查询的目录端点</small>}
          </li>;
        })}
      </ul>
      {!found.length && <p>地点目录没有找到匹配项。</p>}
      {found.length > 8 && <p>找到 {found.length} 个地点。可输入更具体的名称。</p>}
    </div>}
  </section>;
}

export function MapPage(props: Props) {
  const { owner } = useSession();
  const suggestionRunId = props.suggestionId ? props.suggestionRunId : undefined;
  return <ScopedMapPage key={JSON.stringify([owner.id, props.conversationId, props.trip?.trip_id,
    props.trip?.revision, props.suggestionId, suggestionRunId, props.mapSearchRunId])} {...props} suggestionRunId={suggestionRunId} />;
}

function ScopedMapPage({ conversationId, returnHref, onUseInChat, suggestionId, suggestionRunId, mapSearchRunId, trip }: Props) {
  const { api } = useSession();
  const base = "/conversations/" + segment(conversationId);
  const statePath = base + "/state";
  const [loaded, setLoaded] = useState<Loaded>();
  const run = useWorkbenchRun(conversationId, "map", trip ? "trip:" + trip.trip_id + ":" + trip.revision
    : loaded ? "context:" + (loaded.snapshot.trip_context_id ?? 1) : undefined);
  const [draft, setDraft] = useWorkbenchDraft<Draft>(conversationId, "map:" + (suggestionId ?? ""), {},
    trip ? JSON.stringify([trip.trip_id, trip.revision]) : undefined);
  const [loadError, setLoadError] = useState<string>();
  const [reload, setReload] = useState(0);
  const [status, setStatus] = useState("");
  const [failure, setFailure] = useState<string>();
  const [conflict, setConflict] = useState(false);
  const [unavailable, setUnavailable] = useState(false);
  const [operation, setOperation] = useState<"save" | "query" | "chat" | "refresh">();
  const [focusedMarker, setFocusedMarker] = useState<string>();
  const lifetime = useRef<AbortController | undefined>(undefined);
  const mutating = useRef(false);

  useEffect(() => {
    const controller = lifetime.current = new AbortController();
    const { signal } = controller;
    setLoadError(undefined);
    void api<MapSnapshot>(statePath, { signal }).then(async snapshot => {
      const source = (id?: string) => id ? api<Run>("/runs/" + segment(id), { signal }).then(r =>
        r.conversation_id === conversationId && r.run_id === id ? r.result?.result : undefined).catch(() => undefined) : undefined;
      const [options, placesResult, suggestionResult] = await Promise.all([
        api<Options>("/chat/task-options", { signal }), source(mapSearchRunId),
        suggestionRunId === mapSearchRunId ? undefined : source(suggestionRunId),
      ]);
      if (signal.aborted) return;
      const search = object(placesResult?.map_search);
      const result = suggestionRunId === mapSearchRunId ? placesResult : suggestionResult;
      const suggestions = [result, result?.task_suggestion, ...(Array.isArray(result?.task_suggestions) ? result.task_suggestions : [])];
      const suggestion = suggestionId && snapshot.suggestion_states?.[suggestionId] === "ready" ? suggestions.map(object)
        .find(item => item?.suggestion_id === suggestionId && item.task_type === "map_route" &&
          (item.trip_context_id ?? 1) === (snapshot.trip_context_id ?? 1)) : undefined;
      setLoaded({ snapshot, options, suggestion,
        search: typeof search?.query === "string" && Array.isArray(search.places)
          ? { query: search.query, places: search.places } : null });
      if (suggestionId && !suggestion) setFailure("这条路线建议已失效，可以重新填写路线条件。");
    }).catch(error => { if (!signal.aborted) setLoadError(describeError(error)); });
    return () => { controller.abort(); mutating.current = false; };
  }, [api, conversationId, mapSearchRunId, reload, statePath, suggestionId, suggestionRunId]);

  const snapshot = loaded?.snapshot;
  const scope = snapshot?.trip_context_id ?? 1;
  const effectiveTrip = trip ?? snapshot?.trip_ref;
  const working = draft.scope === scope ? draft : {};
  const serverSelection = snapshot?.map_selection ?? EMPTY;
  const places = loaded?.options.places;
  const known = loaded?.options.map_places ?? places ?? [];
  const allowed = useMemo(() => new Set(places?.map(place => place.id)), [places]);
  const suggested = object(loaded?.suggestion?.prefill) ?? object(loaded?.suggestion?.values);
  const suggestedPlaces = useMemo(() => {
    if (!places || !suggested) return EMPTY;
    const lookup = (side: Side) => {
      const place = places.find(candidate => candidate.id === suggested[side]);
      return place ? catalogPoint(place) : null;
    };
    const origin = lookup("origin");
    const destination = lookup("destination");
    return { origin, destination, active_point_id: origin?.point_id ?? destination?.point_id ?? null };
  }, [places, suggested]);
  const selection = working.selection ?? (serverSelection === EMPTY || !snapshot?.map_selection.version ? suggestedPlaces : serverSelection);
  const dirty = Boolean(snapshot && !sameSelection(selection, serverSelection));
  const changedInAnotherView = conflict || Boolean(working.selection && working.baseVersion !== snapshot?.map_selection.version);
  const route = run.run && !working.suppressRoute && !dirty && !changedInAnotherView ?
    readRoute(run.run, conversationId, scope, effectiveTrip, selection) : null;
  const mode = working.mode ?? (suggested?.mode === "walk" || suggested?.mode === "car" ? suggested.mode : undefined) ?? route?.mode ?? "car";
  const currentRoute = route?.mode === mode ? route : null;
  const busy = Boolean(operation) || run.busy;
  const { origin, destination } = selection;
  const both = origin && destination;
  const validPair = !origin || !destination || distinctPoints(origin, destination);
  const routeReady = origin && destination && validPair && allowed.has(origin.point_id) && allowed.has(destination.point_id);
  const mapSelection = useMemo(() => focusedMarker && [origin?.point_id, destination?.point_id].includes(focusedMarker)
    ? { ...selection, active_point_id: focusedMarker } : selection, [selection, focusedMarker, origin, destination]);

  function updateDraft(change: Partial<Draft>) { setDraft({ ...working, ...change, scope }); }

  function choose(side: Side, point: Point | null) {
    if (busy) return;
    const other = side === "origin" ? "destination" : "origin";
    const otherPoint = selection[other];
    if (point && otherPoint && !distinctPoints(point, otherPoint)) {
      setFailure("起点与终点需要是两个不同的地点。");
      return;
    }
    updateDraft({ selection: { ...selection, [side]: point, active_point_id: point?.point_id ?? otherPoint?.point_id ?? null },
      baseVersion: working.selection ? working.baseVersion : snapshot?.map_selection.version,
      terms: { ...working.terms, [side]: "" }, suppressRoute: true, request: undefined });
    setFocusedMarker(undefined);
    setFailure(undefined);
    setStatus("请选择保存地点。");
  }

  function swap() {
    updateDraft({ selection: { origin: selection.destination, destination: selection.origin,
      active_point_id: selection.active_point_id }, baseVersion: working.selection ? working.baseVersion : snapshot?.map_selection.version,
      terms: {}, suppressRoute: true, request: undefined });
    setStatus("起终点已交换，请保存后查询路线。");
    setFailure(undefined);
  }

  function replaceSnapshot(value: Snapshot) {
    setLoaded(previous => previous ? { ...previous, snapshot: value } : previous);
  }

  function sameScope(value: Snapshot) {
    return (value.trip_context_id ?? 1) === scope && (Boolean(trip) || sameTrip(value.trip_ref, effectiveTrip));
  }

  async function work(kind: NonNullable<typeof operation>, task: (signal: AbortSignal) => Promise<void>) {
    const signal = lifetime.current?.signal;
    if (!signal || signal.aborted || mutating.current || run.busy) return;
    mutating.current = true;
    setOperation(kind);
    setFailure(undefined);
    try { await task(signal); }
    catch (error) {
      if (signal.aborted) return;
      if (error instanceof ApiError && [403, 404].includes(error.status)) setUnavailable(true);
      if (error instanceof ApiError && error.status === 409 && error.code !== "MAP_SELECTION_BUSY") setConflict(true);
      setFailure(error instanceof ApiError && error.code === "MAP_SELECTION_BUSY"
        ? "本会话有任务正在运行，结束后可重试。" : describeError(error));
    } finally {
      mutating.current = false;
      if (!signal.aborted) setOperation(undefined);
    }
  }

  async function checkedState(signal: AbortSignal, path = statePath) {
    const latest = await api<Snapshot>(path, { signal });
    if (!sameScope(latest) || latest.map_selection.version !== snapshot?.map_selection.version) {
      throw new ApiError(409, "MAP_SELECTION_CHANGED", "地点或旅行范围已更新。请重新加载后核对。");
    }
    return latest;
  }

  async function save() {
    if (!snapshot || !dirty || !validPair || changedInAnotherView) return;
    await work("save", async signal => {
      const latest = await checkedState(signal);
      const body = selectionPayload(selection);
      const next = await api<Pick<Snapshot, "version" | "map_selection">>(statePath + "/map-selection", {
        method: "PATCH", version: latest.version, body, signal,
      }).catch(async error => {
        // A lost response can follow a committed PATCH. Verify current state before offering a retry.
        if (!(error instanceof ApiError) || (error.status !== 0 && error.status < 500)) throw error;
        const reread = await api<Snapshot>(statePath, { signal }).catch(() => null);
        if (!reread || !sameScope(reread) ||
            JSON.stringify(selectionPayload(reread.map_selection)) !== JSON.stringify(body)) throw error;
        return reread;
      });
      if (signal.aborted) return;
      replaceSnapshot({ ...snapshot, ...next });
      updateDraft({ selection: undefined, baseVersion: next.map_selection.version });
      setStatus(`地点已保存，版本 ${next.map_selection.version}。`);
    });
  }

  async function refresh(keepDraft: boolean) {
    await work("refresh", async signal => {
      const latest = await api<MapSnapshot>(statePath, { signal });
      if (signal.aborted) return;
      const keep = keepDraft && sameScope(latest) && dirty;
      setDraft({ ...(keep ? working : {}), scope: latest.trip_context_id ?? 1, selection: keep ? selection : undefined,
        baseVersion: latest.map_selection.version, request: undefined, suppressRoute: true });
      setLoaded(previous => previous ? { ...previous, snapshot: latest,
        suggestion: suggestionId && latest.suggestion_states?.[suggestionId] === "ready" ? previous.suggestion : undefined } : previous);
      setConflict(false);
      setStatus(keep ? "已读取保存版本，当前选点草稿仍在，请核对后保存。" : "已加载服务器保存的地点。");
    });
  }

  async function query() {
    if (!snapshot || !origin || !destination || !routeReady || dirty || changedInAnotherView) return;
    const parameters: RouteParams = { origin: origin.point_id, destination: destination.point_id, mode };
    const previous = working.request;
    const request = previous && JSON.stringify(previous.parameters) === JSON.stringify(parameters) ? previous :
      { id: crypto.randomUUID(), parameters };
    const form = new URLSearchParams({ form_type: "map_route" });
    const sid = typeof loaded?.suggestion?.suggestion_id === "string" ? loaded.suggestion.suggestion_id : undefined;
    if (sid) form.set("suggestion_id", sid);
    await work("query", async signal => {
      const retained = async () => (await api<Page<Run>>(base + "/runs?limit=1&client_request_id=" + segment(request.id),
        { signal })).items[0];
      const known = previous === request ? await retained() : undefined;
      if (known) {
        updateDraft({ request: undefined, suppressRoute: false });
        run.attach(known.run_id);
        return;
      }
      const latest = await checkedState(signal, statePath + "?" + form);
      if (!latest.form_context || latest.form_context.version !== latest.version) {
        throw new ApiError(409, "MAP_FORM_CHANGED", "路线查询条件已过期，请重新核对。");
      }
      updateDraft({ mode, request, suppressRoute: true });
      const receipt = await api<Pick<Run, "run_id">>(base + "/messages", {
        method: "POST", version: latest.version, formToken: latest.form_context.token, suggestionId: sid, signal,
        body: { client_request_id: request.id, entry_point: "frontend_form", task_request: { task_type: "map_route", parameters },
          ...(trip ? { trip_ref: trip } : {}) },
      }).catch(async error => {
        if (!(error instanceof ApiError) || (error.status !== 0 && error.status < 500)) throw error;
        const recovered = await retained().catch(() => undefined);
        if (!recovered) throw error;
        return recovered;
      });
      if (signal.aborted) return;
      updateDraft({ mode, request: undefined, suppressRoute: false });
      run.attach(receipt.run_id);
      setStatus("");
    });
  }

  function useInChat() {
    if (!onUseInChat || dirty || changedInAnotherView) return;
    void work("chat", async signal => {
      await checkedState(signal);
      if (signal.aborted) return;
      if (currentRoute && Date.parse(currentRoute.expiresAt) > Date.now()) {
        onUseInChat(`关于刚才查询的${currentRoute.title}，`, { query_id: currentRoute.queryId, candidate_id: currentRoute.candidateId });
      } else if (!currentRoute && (selection.origin || selection.destination)) {
        const endpoints = SIDES.flatMap(side => selection[side] ? [`${SIDE_LABEL[side]}${selection[side]?.label}`] : []);
        onUseInChat(`关于地图上已保存的${endpoints.join("、")}，`);
      }
    });
  }

  return <div className="map-react-page">
    <header className="map-react-heading"><h1>地图与路线</h1><Link to={returnHref}>返回聊天</Link></header>
    {!loaded && (loadError ? <div role="alert"><p>{loadError}</p><button type="button" onClick={() => setReload(value => value + 1)}>重新读取</button></div>
      : <p role="status">正在读取会话与地点目录…</p>)}
    {unavailable && <p role="alert">当前会话已不可访问，请返回聊天。</p>}
    {loaded && !unavailable && <div className="map-react-layout">
      <div className="map-react-controls">
        {loaded.suggestion && <p className="map-react-note">聊天带入的地点和方式待核对。</p>}
        <fieldset disabled={busy} className="map-react-inputs" aria-label="路线条件">
          {SIDES.map(side => <Endpoint key={side} side={side} point={selection[side]} term={working.terms?.[side] ?? ""}
            places={known} allowed={allowed} onSearch={term => updateDraft({ terms: { ...working.terms, [side]: term } })}
            onChoose={point => choose(side, point)} onClear={() => choose(side, null)} />)}
          <button className="map-react-swap" type="button" disabled={!selection.origin && !selection.destination} onClick={swap}>交换起终点</button>
          <label className="map-react-mode">出行方式<select value={mode} onChange={event => updateDraft({ mode: event.target.value as Mode,
            suppressRoute: true, request: undefined })}>{Object.entries(MODES).map(([value, name]) => <option key={value} value={value}>{name}</option>)}</select></label>
          <div className="map-react-actions">
            <button type="button" disabled={!dirty || !validPair || changedInAnotherView} onClick={() => { void save(); }}>保存地点</button>
            <button type="button" className="map-react-primary" disabled={!routeReady || dirty || changedInAnotherView}
              onClick={() => { void query(); }}>查询路线</button>
            {changedInAnotherView && <>
              {dirty && <button type="button" onClick={() => { void refresh(true); }}>重新加载并保留草稿</button>}
              <button type="button" onClick={() => { void refresh(false); }}>使用已保存地点</button>
            </>}
          </div>
        </fieldset>
        {Boolean(both) && !routeReady && <p className="map-react-note">路线查询支持两个不同的目录地点。高德地点可保存，供聊天参考。</p>}
        {failure && <p role="alert" className="map-react-note">{failure}</p>}
        {changedInAnotherView && !failure && <p role="alert" className="map-react-note">保存版本已更新，请重新加载后核对地点。</p>}
        {run.error && <p role="alert" className="map-react-note">{run.error}</p>}
        {(status || busy) && <p role="status" className="map-react-note">{operation === "query" || run.busy ? "正在查询路线…" :
          operation === "save" ? "正在保存地点…" : operation ? "正在核对保存状态…" : status}</p>}
        {run.run?.state === "running" && run.run.task_snapshot?.task_type === "map_route" &&
          <button type="button" disabled={run.cancelling} onClick={() => { void run.cancel(); }}>停止路线查询</button>}
        {run.run?.state === "cancelled" && <p role="status" className="map-react-note">路线查询已取消。</p>}
        {run.run && !working.suppressRoute && run.run.state !== "running" && run.run.result?.result?.query_status === "failed" &&
          <p role="alert" className="map-react-note">{run.run.result.assistant_text}</p>}
        {currentRoute && !busy && <section className="map-react-route" aria-label="路线结果">
          <h2>{currentRoute.title}</h2>
          <dl>
            <div><dt>距离</dt><dd>{(currentRoute.distance_m / 1000).toLocaleString("zh-CN", { maximumFractionDigits: 3 })} 公里</dd></div>
            <div><dt>{MODES[currentRoute.mode]}估时</dt><dd>{Math.ceil(currentRoute.duration_s / 60)} 分钟</dd></div>
            <div><dt>来源</dt><dd>{currentRoute.source}</dd></div>
            <div><dt>查询时间</dt><dd><time dateTime={currentRoute.checked_at}>{currentRoute.checked_at.replace("T", " ")}</time></dd></div>
          </dl>
          {!currentRoute.geometry && <p className="map-react-note">供应商未返回轨迹，地图仅显示起终点。</p>}
          {Date.parse(currentRoute.expiresAt) <= Date.now() && <p>查询结果已过期，请重新查询后带入聊天。</p>}
        </section>}
        {onUseInChat && !dirty && !changedInAnotherView && (selection.origin || selection.destination) &&
          <button type="button" className="map-react-back" disabled={busy || Boolean(currentRoute && Date.parse(currentRoute.expiresAt) <= Date.now())}
            onClick={useInChat}>{currentRoute ? "带入聊天" : "用已保存地点继续聊天"}</button>}
      </div>
      <MapSurface api={api} config={loaded.options.map_config} initialSearch={loaded.search}
        selection={mapSelection} geometry={currentRoute?.geometry ?? null} busy={busy} onChoose={choose}
        onPick={id => { if (!busy) setFocusedMarker(id); }} />
    </div>}
  </div>;
}
