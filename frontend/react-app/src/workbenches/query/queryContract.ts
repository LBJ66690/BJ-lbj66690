import type { TripRef } from "../../api/types";

export type QueryKind = "rail" | "flight" | "hotel";
export type QueryTarget = { query_id: string; candidate_id: string };
type FieldSource = "suggestion" | "draft" | "default";
export type QueryDraft = {
  values: Record<string, string>;
  sources: Record<string, FieldSource>;
};
export type QuerySuggestion = { id: string; values: Record<string, unknown>; provenance?: Record<string, unknown> };
export type QueryPageProps = {
  conversationId: string;
  tripRef?: TripRef | null;
  suggestion?: QuerySuggestion;
  onOpenChat: (runId?: string) => void;
  onAsk?: (target: QueryTarget, text?: string) => void;
};
export type CatalogRow = { id: string; label: string; city?: string; address?: string };
export type Catalog = { stations: CatalogRow[]; hotel_areas: CatalogRow[]; places: CatalogRow[] };
export type Snapshot = {
  version: number;
  form_context?: { token: string; version: number };
  trip_context_id?: number;
  trip_ref?: TripRef | null;
  selected_query_candidate?: QueryTarget | null;
  selected_query_items?: (QueryTarget & { task_type: string; title: string; date: string | null })[];
  suggestion_states?: Record<string, string>;
};
export type QueryValidation =
  | { parameters: Record<string, string | number | boolean | number[]> }
  | { field: string; message: string };

export const QUERY_PAGES = {
  rail: {
    title: "火车票查询", type: "rail_search",
    note: "请从车站目录选择出发站和到达站。儿童票价以实际出票条件为准。",
    defaults: { origin_city: "", origin: "", destination_city: "", destination: "", date: "", adults: "1", children: "0",
      arrival_from: "", arrival_to: "", max_results: "" },
  },
  flight: {
    title: "航班查询", type: "flight_search",
    note: "中国大陆单程直飞。展示单人基础参考价，税费及最终支付价待核实。",
    defaults: { origin: "", destination: "", depart_date: "", adults: "1", cabin: "economy", max_results: "3" },
  },
  hotel: {
    title: "酒店搜索", type: "hotel_search",
    note: "按入住日期、人数与房间数查询，库存、税费及最终支付价待核实。",
    defaults: { place_id: "", check_in: "", check_out: "", adults: "2", children: "0", child_ages: "",
      rooms: "1", next_stop_id: "", max_nightly_yuan: "" },
  },
} as const;

export const CABINS = [
  { id: "economy", label: "经济舱" },
  { id: "premium_economy", label: "高端经济舱" },
  { id: "business", label: "公务舱" },
  { id: "first", label: "头等舱" },
];

const DAY = 86_400_000;

function dateValue(value: string) {
  const millis = new Date(value + "T00:00:00Z").getTime();
  return Number.isFinite(millis) && new Date(millis).toISOString().slice(0, 10) === value ? millis : NaN;
}

export function addNights(value: string, nights: number) {
  const millis = dateValue(value);
  return Number.isFinite(millis) && Number.isInteger(nights) && nights >= 1 && nights <= 14
    ? new Date(millis + nights * DAY).toISOString().slice(0, 10) : "";
}

export function countNights(checkIn: string, checkOut: string) {
  return (dateValue(checkOut) - dateValue(checkIn)) / DAY;
}

export function chinaToday() {
  return new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai" }).format(new Date());
}

export function createDraft(kind: QueryKind, suggestion?: QuerySuggestion): QueryDraft {
  const values: QueryDraft["values"] = { ...QUERY_PAGES[kind].defaults };
  const sources: QueryDraft["sources"] = {};
  for (const name of Object.keys(values)) {
    const entry = suggestion?.values[name];
    if (name === "child_ages" && Array.isArray(entry) && entry.every(Number.isInteger)) {
      values[name] = entry.join("、");
      sources[name] = "suggestion";
    } else if (typeof entry === "string" || typeof entry === "number") {
      values[name] = String(entry);
      sources[name] = "suggestion";
    } else if (values[name]) {
      sources[name] = "default";
    }
  }
  if (kind === "hotel" && values.check_in && typeof suggestion?.values.nights === "number") {
    values.check_out = addNights(values.check_in, suggestion.values.nights);
    if (values.check_out) sources.check_out = "suggestion";
  }
  return { values, sources };
}

export function sourceLabel(name: string, draft: QueryDraft, suggestion?: QuerySuggestion) {
  if (!draft.values[name]) return suggestion ? "待填写" : "";
  if (draft.sources[name] === "draft") return "本次输入 · 待确认";
  if (draft.sources[name] === "suggestion") {
    const provenance = suggestion?.provenance?.[name];
    if (provenance && typeof provenance === "object") {
      if ("confirmed_input" in provenance && provenance.confirmed_input === true &&
          "version" in provenance && Number.isSafeInteger(provenance.version) &&
          ("source_quote" in provenance && typeof provenance.source_quote === "string" && provenance.source_quote.trim() ||
            "source" in provenance && provenance.source === "frontend_form")) return "用户已确认";
      if ("source" in provenance && (provenance.source === "model" || provenance.source === "default")) {
        return "模型建议 · 待确认";
      }
    }
    return "对话带入 · 待核对";
  }
  return draft.sources[name] === "default" ? "默认值 · 待确认" : "";
}

export function validateQuery(kind: QueryKind, values: QueryDraft["values"], catalog?: Catalog): QueryValidation {
  const { origin, origin_city, destination, destination_city, check_in, check_out, place_id, next_stop_id } = values;
  const dateName = { rail: "date", flight: "depart_date", hotel: "check_in" }[kind];
  const date = values[dateName];
  const adults = Number(values.adults);
  if (!Number.isFinite(dateValue(date)) || date < chinaToday()) {
    return { field: dateName, message: "请选择今天或以后的日期。" };
  }
  if (!/^\d+$/.test(values.adults) || !Number.isInteger(adults) || adults < 1 || adults > 9) {
    return { field: "adults", message: "成人数量为 1 至 9 位。" };
  }
  if (kind !== "hotel" && origin.trim().toLowerCase() === destination.trim().toLowerCase()) {
    return { field: "destination", message: "请选择与出发地不同的到达地。" };
  }
  if (kind === "flight") {
    const max = Number(values.max_results);
    if (!/^\d+$/.test(values.max_results) || max < 1 || max > 12) {
      return { field: "max_results", message: "最多返回 1 至 12 班航班。" };
    }
    if (!origin.trim() || !destination.trim()) {
      return { field: origin.trim() ? "destination" : "origin", message: "请输入城市或国内机场三字码。" };
    }
    if (!CABINS.some(option => option.id === values.cabin)) return { field: "cabin", message: "请选择舱位。" };
    return { parameters: { origin: origin.trim(), destination: destination.trim(), depart_date: date, adults,
      cabin: values.cabin, max_results: max, nonstop: true, currency: "CNY" } };
  }
  const children = Number(values.children);
  const maxChildren = kind === "rail" ? 5 : 3;
  if (!/^\d+$/.test(values.children) || children < 0 || children > maxChildren) {
    return { field: "children", message: `儿童数量为 0 至 ${maxChildren} 位。` };
  }
  if (kind === "rail") {
    for (const [field, station, city] of [["origin", origin, origin_city], ["destination", destination, destination_city]]) {
      if (!catalog?.stations.some(row => row.id === station && row.city === city)) {
        return { field, message: "请从所选城市的目录中选择车站。" };
      }
    }
    const { arrival_from, arrival_to, max_results } = values;
    const clock = /^(?:[01][0-9]|2[0-3]):[0-5][0-9]$/;
    if ((arrival_from || arrival_to) && (!clock.test(arrival_from) || !clock.test(arrival_to) || arrival_from > arrival_to)) {
      return { field: "arrival_from", message: "请填写同一天内的完整到达时段，结束时间须不早于开始时间。" };
    }
    const max = Number(max_results);
    if (max_results && (!/^\d+$/.test(max_results) || max < 1 || max > 8)) {
      return { field: "max_results", message: "最多比较 1 至 8 趟列车。" };
    }
    return { parameters: { origin, origin_city, destination, destination_city, date, adults, children,
      ...(arrival_from ? { arrival_from, arrival_to } : {}), ...(max_results ? { max_results: max } : {}) } };
  }
  const nights = countNights(check_in, check_out);
  if (!Number.isInteger(nights) || nights < 1 || nights > 14) {
    return { field: "check_out", message: "退房日期须晚于入住日期，最多住 14 晚。" };
  }
  const ages = values.child_ages.trim() ? values.child_ages.trim().split(/[、,，\s]+/) : [];
  if (ages.length !== children || ages.some(age => !/^\d{1,2}$/.test(age) || Number(age) > 17)) {
    return { field: "child_ages", message: "请为每位儿童填写 0 至 17 周岁的年龄。没有儿童时请留空。" };
  }
  const rooms = Number(values.rooms);
  if (!/^\d+$/.test(values.rooms) || rooms < 1 || rooms > 3) {
    return { field: "rooms", message: "房间数量为 1 至 3 间。" };
  }
  if (!catalog?.hotel_areas.some(row => row.id === place_id)) {
    return { field: "place_id", message: "请从目录选择入住区域。" };
  }
  if (next_stop_id && !catalog.places.some(row => row.id === next_stop_id)) {
    return { field: "next_stop_id", message: "请从目录重新选择下一站。" };
  }
  const { max_nightly_yuan } = values;
  const maxNightly = Number(max_nightly_yuan);
  if (max_nightly_yuan && (!/^\d+$/.test(max_nightly_yuan) || maxNightly < 1 || maxNightly > 1_000_000)) {
    return { field: "max_nightly_yuan", message: "每晚上限须为 1 至 1,000,000 元的整数。" };
  }
  return { parameters: { place_id, check_in, nights, adults, children, child_ages: ages.map(Number), rooms,
    ...(next_stop_id ? { next_stop_id } : {}), ...(max_nightly_yuan ? { max_nightly_yuan: maxNightly } : {}) } };
}
