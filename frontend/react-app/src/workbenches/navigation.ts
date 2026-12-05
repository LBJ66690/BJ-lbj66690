import { segment } from "../api/client";

export const kinds = ["rail", "flight", "hotel", "map", "itinerary"] as const;
export type WorkbenchKind = typeof kinds[number];
export type ResultTarget = { query_id: string; candidate_id: string };
export const workbenchTitles: Record<WorkbenchKind, string> = {
  rail: "火车票", flight: "航班", hotel: "酒店", map: "地图与路线", itinerary: "行程规划",
};

export function isWorkbenchKind(value: unknown): value is WorkbenchKind {
  return kinds.some(kind => kind === value);
}

export function kindForTask(value: unknown): WorkbenchKind | undefined {
  switch (value) {
    case "rail": case "rail_search": return "rail";
    case "flight": case "flight_search": return "flight";
    case "hotel": case "hotel_search": return "hotel";
    case "map": case "map_search": case "map_route": return "map";
    case "itinerary": case "itinerary_plan": case "trip_plan": return "itinerary";
  }
}

export function chatPath(conversationId?: string) {
  return conversationId ? "/c/" + segment(conversationId) : "/";
}

export function workbenchPath(kind: WorkbenchKind, conversationId?: string, query?: Record<string, string>) {
  const suffix = query ? new URLSearchParams(query).toString() : "";
  return (conversationId ? chatPath(conversationId) : "") + "/workbench/" + kind + (suffix ? "?" + suffix : "");
}

export function record(value: unknown): Record<string, unknown> | undefined {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown> : undefined;
}

export function suggestions(result?: Readonly<Record<string, unknown>>) {
  if (!result) return [];
  const entries = [result.kind === "task_suggestion" ? result : result.task_suggestion,
    ...(Array.isArray(result.task_suggestions) ? result.task_suggestions : [])];
  const byId = new Map<string, Record<string, unknown>>();
  for (const entry of entries) {
    const suggestion = record(entry);
    if (suggestion?.kind === "task_suggestion" && typeof suggestion.suggestion_id === "string") {
      byId.set(suggestion.suggestion_id, suggestion);
    }
  }
  return [...byId.values()];
}
