import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import type { Api } from "../../api/client";
import { addNights, CABINS, chinaToday, countNights, QUERY_PAGES, sourceLabel, type Catalog, type CatalogRow,
  type QueryDraft, type QueryKind, type QuerySuggestion } from "./queryContract";

export type FieldError = { field: string; message: string };
type Props = {
  api: Api;
  kind: QueryKind;
  catalog?: Catalog;
  draft: QueryDraft;
  suggestion?: QuerySuggestion;
  error: FieldError | null;
  disabled: boolean;
  enabled: boolean;
  onUpdate: (values: Record<string, string>) => void;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void;
  onFieldError: (error: FieldError) => void;
};

const rowsFor = (city: string, catalog?: Catalog) => catalog?.stations.filter(row => row.city === city) ?? [];

function useCityStations(api: Api, city: string, catalog?: Catalog) {
  const [response, setResponse] = useState<{ city: string; rows: CatalogRow[] }>();
  useEffect(() => {
    if (!city || !catalog) return;
    const controller = new AbortController();
    void api<{ stations: CatalogRow[] }>("/chat/task-stations?" + new URLSearchParams({ city }), {
      signal: controller.signal,
    }).then(({ stations }) => {
      if (controller.signal.aborted) return;
      const known = new Set(rowsFor(city, catalog).map(row => row.id));
      setResponse({ city, rows: stations.filter(row => row.city === city && known.has(row.id)) });
    }, () => { /* The local catalog remains the verified fallback. */ });
    return () => controller.abort();
  }, [api, catalog, city]);
  return response?.city === city && response.rows.length ? response.rows : rowsFor(city, catalog);
}

export function TaskForm({ api, kind, catalog, draft, suggestion, error, disabled, enabled, onUpdate, onSubmit, onFieldError }: Props) {
  const values = draft.values;
  const form = useRef<HTMLFormElement>(null);
  const [placeSearch, setPlaceSearch] = useState("");
  const fromStations = useCityStations(api, kind === "rail" ? values.origin_city : "", catalog);
  const toStations = useCityStations(api, kind === "rail" ? values.destination_city : "", catalog);
  const cities = [...new Set((catalog?.stations ?? []).flatMap(row => row.city ? [row.city] : []))]
    .map(city => ({ id: city, label: city }));

  useEffect(() => {
    if (error) form.current?.querySelector<HTMLElement>("#travel-query-" + error.field)?.focus();
  }, [error]);

  function submit(event: FormEvent<HTMLFormElement>) {
    if (kind === "rail") {
      const stationSets = { origin: fromStations, destination: toStations };
      for (const [name, stations] of Object.entries(stationSets)) {
        if (values[name] && !stations.some(station => station.id === values[name])) {
          event.preventDefault();
          onFieldError({ field: name, message: "车站候选已更新，请从当前目录重新选择。" });
          return;
        }
      }
    }
    onSubmit(event);
  }

  function field(name: string, label: string, render: (id: string, describedBy: string | undefined) => ReactNode) {
    const id = "travel-query-" + name;
    const source = sourceLabel(name, draft, suggestion);
    const fieldError = error?.field === name;
    const hint = source || fieldError ? id + "-hint" : undefined;
    return <div className="query-field">
      <label htmlFor={id}>{label}</label>
      {render(id, hint)}
      {hint && <small id={hint} className={fieldError ? "query-field__error" : undefined}>
        {fieldError ? error.message : source}
      </small>}
    </div>;
  }

  function input(name: string, label: string, type: string, attributes: {
    min?: string | number; max?: string | number; placeholder?: string; maxLength?: number;
  } = {}, onChange = (value: string) => onUpdate({ [name]: value })) {
    return field(name, label, (id, hint) => <input id={id} name={name} type={type}
      value={values[name] ?? ""} aria-invalid={error?.field === name || undefined} aria-describedby={hint}
      onChange={event => onChange(event.currentTarget.value)} {...attributes} />);
  }

  function select(name: string, label: string, options: CatalogRow[], blank?: string,
    update = (value: string) => onUpdate({ [name]: value })) {
    return field(name, label, (id, hint) => <select id={id} name={name}
      value={values[name]} aria-invalid={error?.field === name || undefined} aria-describedby={hint}
      onChange={event => update(event.currentTarget.value)}>
      {blank !== undefined && <option value="">{blank}</option>}
      {options.map(row => <option key={row.id} value={row.id}>{row.label}</option>)}
    </select>);
  }

  function railEndpoint(side: "origin" | "destination", stations: CatalogRow[]) {
    const city = side + "_city";
    const label = side === "origin" ? "出发" : "到达";
    return <div className="query-endpoint">
      {select(city, label + "城市", cities, "请选择城市", value => onUpdate({ [city]: value, [side]: "" }))}
      {select(side, label + "车站", stations, values[city] ? "请选择车站" : "请先选择城市")}
    </div>;
  }

  function swap() {
    onUpdate({
      origin: values.destination, destination: values.origin,
      ...(kind === "rail" ? { origin_city: values.destination_city, destination_city: values.origin_city } : {}),
    });
  }

  const swapControl = <button type="button" className="query-swap" onClick={swap} aria-label="交换起终点" title="交换起终点">⇄</button>;
  const adults = input("adults", "成人数量", "number", { min: 1, max: 9 });
  const nights = countNights(values.check_in, values.check_out);
  const search = placeSearch.trim().toLowerCase();
  const places = catalog?.places.filter(row => row.id === values.next_stop_id ||
    (row.label + " " + (row.address ?? "")).toLowerCase().includes(search)) ?? [];

  return <form ref={form} className={`query-form query-form--${kind}`} aria-label={QUERY_PAGES[kind].title + "条件"}
    onSubmit={submit} noValidate>
    <fieldset disabled={disabled}>
      <legend>查询条件</legend>
      {kind === "rail" && <>
        <div className="query-endpoints">{railEndpoint("origin", fromStations)}{swapControl}{railEndpoint("destination", toStations)}</div>
        <div className="query-form__grid">
          {input("date", "出发日期", "date", { min: chinaToday() })}
          {adults}
          {input("children", "儿童数量", "number", { min: 0, max: 5 })}
        </div>
        <details open={error?.field === "arrival_from" || error?.field === "max_results" ? true : undefined}>
          <summary>更多条件</summary>
          <div className="query-form__grid">
            {input("arrival_from", "优先到达起时", "time")}
            {input("arrival_to", "优先到达止时", "time")}
            {input("max_results", "最多比较车次数", "number", { min: 1, max: 8 })}
          </div>
        </details>
      </>}
      {kind === "flight" && <>
        <div className="query-endpoints">
          {input("origin", "出发城市或机场", "text", { placeholder: "如上海或 PVG", maxLength: 120 })}
          {swapControl}
          {input("destination", "到达城市或机场", "text", { placeholder: "如贵阳或 KWE", maxLength: 120 })}
        </div>
        <div className="query-form__grid">
          {input("depart_date", "出发日期", "date", { min: chinaToday() })}
          {adults}
          {select("cabin", "舱位", CABINS)}
        </div>
        <details open={error?.field === "max_results" ? true : undefined}>
          <summary>更多条件</summary>
          <div className="query-form__grid">
            {input("max_results", "最多返回航班数", "number", { min: 1, max: 12 })}
            <div className="query-field"><span>航线类型</span><strong>仅直飞</strong></div>
          </div>
        </details>
      </>}
      {kind === "hotel" && <>
        {select("place_id", "入住区域", catalog?.hotel_areas ?? [], "请选择入住区域")}
        <div className="query-form__grid">
          {input("check_in", "入住日期", "date", { min: chinaToday() }, value => {
            onUpdate({ check_in: value, check_out: addNights(value, Number.isInteger(nights) && nights >= 1 && nights <= 14 ? nights : 1) });
          })}
          {input("check_out", "退房日期", "date", { min: addNights(values.check_in, 1), max: addNights(values.check_in, 14) })}
          {Number.isInteger(nights) && nights >= 1 && nights <= 14 && <div className="query-field query-form__nights">
            <span>入住晚数</span><strong>{nights} 晚</strong>
          </div>}
        </div>
        <div className="query-form__grid">
          {adults}
          {input("children", "儿童数量", "number", { min: 0, max: 3 }, value => {
            onUpdate(value === "0" ? { children: value, child_ages: "" } : { children: value });
          })}
          {input("rooms", "房间数量", "number", { min: 1, max: 3 })}
          {input("max_nightly_yuan", "每晚上限（元，选填）", "number", { min: 1, max: 1_000_000 })}
        </div>
        {(Number(values.children) > 0 || values.child_ages || error?.field === "child_ages") && input(
          "child_ages", "儿童周岁", "text", { placeholder: "例如 3、7", maxLength: 24 })}
        <details open={values.next_stop_id || error?.field === "next_stop_id" ? true : undefined}>
          <summary>下一站（选填）</summary>
          <div className="query-form__grid">
            <div className="query-field">
              <label htmlFor="travel-query-next-search">搜索下一站</label>
              <input id="travel-query-next-search" type="search" value={placeSearch}
                onChange={event => setPlaceSearch(event.currentTarget.value)} placeholder="按地点或地区搜索" />
            </div>
            {select("next_stop_id", "下一站", places, places.length ? "请选择确认的地点" : "暂无匹配地点")}
          </div>
          {values.next_stop_id && <small>{places.find(row => row.id === values.next_stop_id)?.address}</small>}
        </details>
      </>}
      <div className="query-form__submit">
        <button className="query-primary" type="submit" disabled={!enabled}>确认并开始查询</button>
      </div>
    </fieldset>
  </form>;
}
