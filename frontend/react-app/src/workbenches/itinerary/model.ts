export type Evidence = {
  evidence_id?: string; title?: string; publisher?: string; source_scope?: string; evidence_type?: string;
  url?: string; checked_at?: string; target_date?: string; valid_from?: string; valid_until?: string;
  status?: string; data_mode?: string; source_kind?: string; source_url?: string; applies_to?: string[]; collected_at?: string;
};

type Leg = {
  mode?: string; travel_min?: number | null; status?: string; from_label?: string; to_label?: string;
  distance_m?: number; duration_s?: number; data_mode?: string; evidence_ids?: string[];
};

export type Stop = {
  stop_id: string; label: string; poi_id?: string; entrance_id?: string; plan_role?: string;
  arrival_local?: string | null; departure_local?: string | null; suggested_start_local?: string | null;
  suggested_end_local?: string | null; completed?: boolean; locked?: boolean; required?: boolean;
  incoming_leg?: Leg; cost?: { total_fen?: number | null; currency?: string };
  opening?: { status?: string; reason?: string }; evidence_ids?: string[];
};

export type Block = {
  block_id: string; kind: "rest" | "meal"; starts_at: string; ends_at: string; location_ref?: string | null;
  completed?: boolean; required?: boolean; locked?: boolean; incoming_leg?: Leg;
};

export type Day = {
  date?: string; day_id?: string; stops: Stop[]; time_blocks?: Block[];
  window?: { starts_at: string; ends_at: string };
  travel_between_days?: { from_area?: string; to_area?: string; earliest_arrival?: string | null;
    status?: string; segments?: (Leg & { minutes?: number | null; note?: string })[]; evidence_ids?: string[] };
  local_transfers?: { purpose: string; depart_at: string; from_label: string; to_label: string;
    bus?: { line?: string; minutes?: number }; taxi?: { minutes?: number; price_fen?: number | null } }[];
  lodging_plan?: { area_hint?: string | null; same_as_previous?: boolean };
  lodging?: { label: string; check_in?: string; nights?: number; evidence_ids?: string[] };
  meal?: { label: string; opening_status?: string; evidence_ids?: string[] };
  park_guidance?: { entry?: string; status?: string; ticket_channel?: string; evidence_ids?: string[] };
};

type ReturnLock = { lock_id?: string; stable_id?: string; departure_at?: string; train_number?: string;
  station_id?: string; fields?: ReturnLock; kind?: string };

type Budget = {
  currency?: string; cap_fen?: number | null; total_fen?: number | null; known_lower_fen?: number;
  items?: { item_id?: string; category: string; subtotal_fen?: number | null; missing_reason?: string;
    evidence_ids?: string[] }[];
};

export type Timeline = {
  kind: "itinerary"; data_mode?: string; feasibility?: string; days: Day[]; pending?: string[];
  budget?: Budget; party?: { adults?: number; children?: number; travelers_total?: number };
  locked_items?: ReturnLock[]; evidence_ids?: string[];
  return_leg?: Leg & { arrival_at?: string; departure_at?: string; buffer_min?: number };
  map_points?: { id: string; label: string; latitude?: number; longitude?: number }[];
  validation_report?: { rule_results?: { rule_id?: string; status: string; message?: string;
    reason_code?: string; evidence_ids?: string[] }[] };
};

type Reply<T> = { result: T; evidence?: Evidence[] };
type Fields = Record<string, unknown>;
type Provenance = Record<string, { source?: string; confirmation?: string }>;
export type Draft = {
  draft_id: string; draft_version: number; confirmation_token?: string; unknowns?: string[];
  next_question?: string | null; fields?: Fields; provenance?: Provenance; timeline?: Reply<Timeline> | null;
  locked_items?: ReturnLock[];
};
export type TripRevision = {
  trip_id: string; revision: number; fields?: Fields; provenance?: Provenance;
  locked_items?: ReturnLock[]; timeline?: Reply<Timeline> | null; title?: string;
};

export type Proposal = {
  kind: "patch_preview"; proposal_id: string; trip_id: string; base_revision: number; expires_at?: string;
  rule_status?: string; save_status?: string; needs_user_choice?: boolean; pending?: string[];
  scope?: { dates?: string[] }; unchanged?: string[];
  changes?: { stop_id?: string; before: string; after: string }[];
  time_impact?: { delta_min?: number | null; return_buffer_min?: number | null };
  cost_impact?: { status?: string; delta_fen?: number | null; known_delta_fen?: number | null;
    after_total_fen?: number | null; currency?: string; missing_item_ids?: string[] };
  route_changes?: { stop_id?: string; before_min?: number | null; after_min?: number | null }[];
  next_stop_impact?: { date: string; before?: string; after?: string }[];
};

export type PatchReply = Reply<Proposal | { kind: "unavailable"; action?: string }>;
export type PatchReceipt = { save_status?: string; trip_id: string; revision?: number; proposal_id?: string };
export type ExportReply = { result: { artifact_id?: string; revision?: number; status?: string; action?: string;
  format?: "html" | "pdf"; actual_format?: "html" | "pdf" }; download_url?: string };

export const conditionLabels: Record<string, string> = {
  destination: "目的地", start_date: "出发日期", days: "旅行天数", adults: "成人数",
  children: "儿童数", pace: "旅行节奏", must_visit: "必去地点",
};

export const fieldLabel = (field: string) => conditionLabels[field] ?? field;
export const time = (value?: string | null) => value?.slice(11, 16) || "";
export const dateTime = (value?: string | null) => value?.slice(0, 16).replace("T", " ") || "";
export const amount = (fen?: number | null, currency = "CNY") => Number.isFinite(fen)
  ? new Intl.NumberFormat("zh-CN", { style: "currency", currency: /^[A-Z]{3}$/.test(currency) ? currency : "CNY" })
    .format(Number(fen) / 100) : "待核实";
export const minutes = (value?: number | null) => Number.isFinite(value) ? `${value} 分钟` : "待核实";
export const isProtected = (item: Stop | Block, ids: Set<string>) => item.locked || item.completed ||
  item.required || ids.has("stop_id" in item ? item.stop_id : item.block_id);
export const feasibilityLabel = (status?: string) => status === "conflict" ? "有冲突"
  : status === "verified" ? "已核实" : "待核实";

export function lockIds(resource: Draft | TripRevision, timeline: Timeline) {
  const ids = new Set<string>();
  for (const lock of [...(resource.locked_items ?? []), ...(timeline.locked_items ?? [])]) {
    const id = lock.stable_id ?? lock.lock_id;
    if (id) ids.add(id);
  }
  return ids;
}

export function activityLabel(timeline: Timeline, id?: string | null): string | undefined {
  if (!id) return;
  return timeline.map_points?.find(point => point.id === id)?.label ??
    timeline.days.flatMap(day => day.stops).find(stop => stop.stop_id === id)?.label ??
    timeline.days.flatMap(day => day.time_blocks ?? []).find(block => block.block_id === id)?.kind
      ?.replace("meal", "用餐").replace("rest", "休息") ??
    (id === "return-ticket" ? "返程票" : id.startsWith("day:") ? id.slice(4) : undefined);
}

export function evidenceFor(timeline: Timeline, evidence: Evidence[]) {
  const ids = new Set([
    ...(timeline.evidence_ids ?? []), ...(timeline.return_leg?.evidence_ids ?? []),
    ...(timeline.budget?.items ?? []).flatMap(item => item.evidence_ids ?? []),
    ...(timeline.validation_report?.rule_results ?? []).flatMap(rule => rule.evidence_ids ?? []),
    ...timeline.days.flatMap(day => [
      ...(day.travel_between_days?.evidence_ids ?? []), ...(day.park_guidance?.evidence_ids ?? []),
      ...(day.lodging?.evidence_ids ?? []), ...(day.meal?.evidence_ids ?? []),
      ...day.stops.flatMap(stop => [...(stop.evidence_ids ?? []), ...(stop.incoming_leg?.evidence_ids ?? [])]),
      ...(day.time_blocks ?? []).flatMap(block => block.incoming_leg?.evidence_ids ?? []),
    ]),
  ]);
  return evidence.filter(row => row.evidence_id && ids.has(row.evidence_id));
}
