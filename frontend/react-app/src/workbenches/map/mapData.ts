import type { Run, TripRef } from "../../api/types";

export type Side = "origin" | "destination";
export type Mode = "car" | "walk";
export type Coordinates = { longitude: number; latitude: number; coordinate_system: "WGS84" | "GCJ02" };
export type Marker = Coordinates & { point_id: string; label: string };
export type Point = Marker & {
  address: string; source: "catalog" | "amap_poi" | "amap_click"; provider_id?: string; confirmed_at?: string;
};
export type Place = {
  id: string; label: string; address: string; region?: string; kind?: string; aliases?: string[];
  coordinates: { longitude: number; latitude: number; system: Coordinates["coordinate_system"] } | null;
};
export type Options = { places: Place[]; map_places?: Place[]; map_config?: { enabled?: boolean } };
export type Selection<T = Point> = Record<Side, T | null> & { active_point_id: string | null };
export type Snapshot = {
  version: number;
  map_selection: Selection & { version: number; updated_at: string | null };
  trip_context_id?: number;
  trip_ref?: TripRef | null;
  form_context?: { version: number; token: string };
};
export type MapSearchPlace = Point & { city: string; district: string; poi_type: string };
export type MapSearch = { query: string; places: MapSearchPlace[] };
export type ClickPoint = Coordinates & {
  id: number; status: "loading" | "ready" | "failed";
  address?: { formatted_address: string } | null;
};
export type RouteParams = { origin: string; destination: string; mode: Mode };
export type Route = RouteParams & {
  distance_m: number; duration_s: number; checked_at: string; source: string;
  title: string; reference: string; queryId: string; candidateId: string; expiresAt: string;
  geometry: [number, number][] | null;
};

export const SIDES = ["origin", "destination"] as const;
export const SIDE_LABEL = { origin: "起点", destination: "终点" };
export const MODES = { car: "驾车", walk: "步行" };
export const EMPTY: Selection = { origin: null, destination: null, active_point_id: null };

export function catalogPoint(place: Place): Point | null {
  if (!place.coordinates) return null;
  const { latitude, longitude, system } = place.coordinates;
  return { point_id: place.id, label: place.label, address: place.address, latitude, longitude,
    coordinate_system: system, source: "catalog" };
}

export function clickedPoint(click: ClickPoint): Point | null {
  const address = click.address?.formatted_address;
  if (!address || click.status !== "ready") return null;
  const { longitude, latitude } = click;
  return { point_id: `amap:click:${Math.round(longitude * 1e6)}_${Math.round(latitude * 1e6)}`,
    label: address.slice(0, 120), address, longitude, latitude, coordinate_system: "GCJ02", source: "amap_click" };
}

export function markers(selection: Selection): Selection<Marker> {
  function marker(point: Point | null) {
    if (!point) return null;
    const { point_id, label, longitude, latitude, coordinate_system } = point;
    return { point_id, label, longitude, latitude, coordinate_system };
  }
  return { origin: marker(selection.origin), destination: marker(selection.destination), active_point_id: selection.active_point_id };
}

export function selectionPayload(selection: Selection): Selection {
  function payload(point: Point | null): Point | null {
    if (!point) return null;
    const { point_id, label, address, longitude, latitude, coordinate_system, source, provider_id } = point;
    return { point_id, label, address, longitude, latitude, coordinate_system, source,
      ...(provider_id ? { provider_id } : {}) };
  }
  return { origin: payload(selection.origin), destination: payload(selection.destination), active_point_id: selection.active_point_id };
}

export function sameEndpoints(left: Selection, right: Selection) {
  return SIDES.every(side => left[side]?.point_id === right[side]?.point_id);
}

export function sameSelection(left: Selection, right: Selection) {
  return sameEndpoints(left, right) && left.active_point_id === right.active_point_id;
}

export function distinctPoints(first: Point, second: Point) {
  return first.point_id !== second.point_id && (first.coordinate_system !== second.coordinate_system ||
    first.longitude !== second.longitude || first.latitude !== second.latitude);
}

export function sameTrip(first?: TripRef | null, second?: TripRef | null) {
  return first?.trip_id === second?.trip_id && first?.revision === second?.revision;
}

export function object(value: unknown): Record<string, unknown> | undefined {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : undefined;
}

function line(value: unknown): Route["geometry"] {
  const shape = object(value);
  if (shape?.type !== "LineString" || !Array.isArray(shape.coordinates) || shape.coordinates.length < 2 ||
      shape.coordinates.length > 5000) return null;
  return shape.coordinates.every((pair: unknown) => Array.isArray(pair) && pair.length === 2 &&
    Number.isFinite(pair[0]) && Math.abs(pair[0]) <= 180 && Number.isFinite(pair[1]) && Math.abs(pair[1]) <= 90)
    ? shape.coordinates : null;
}

export function readRoute(run: Pick<Run, "result" | "state">, conversationId: string, context: number,
                          trip: TripRef | null | undefined, selection: Selection): Route | null {
  const result = run.result?.result;
  if (run.state !== "completed" || result?.kind !== "structured_task" || result.task_type !== "map_route" ||
      result.conversation_id !== conversationId || (result.trip_context_id ?? 1) !== context ||
      !sameTrip(object(result.trip_ref) as TripRef | undefined, trip) ||
      !Array.isArray(result.evidence_ids) || !result.evidence_ids.length || !Array.isArray(result.cards) ||
      typeof result.query_id !== "string" || typeof result.expires_at !== "string") return null;
  const card = object(result.cards[0]);
  const route = object(card?.map_route);
  const origin = object(route?.origin)?.id;
  const destination = object(route?.destination)?.id;
  if (!route || typeof origin !== "string" || typeof destination !== "string" || origin !== selection.origin?.point_id ||
      destination !== selection.destination?.point_id || (route.mode !== "car" && route.mode !== "walk") ||
      typeof route.distance_m !== "number" || !Number.isFinite(route.distance_m) || route.distance_m < 0 ||
      typeof route.duration_s !== "number" || !Number.isFinite(route.duration_s) || route.duration_s < 0 ||
      typeof route.source !== "string" || typeof route.checked_at !== "string" ||
      typeof card?.title !== "string" || typeof card.reference !== "string" || typeof card.candidate_id !== "string") return null;
  return { origin, destination, mode: route.mode, distance_m: route.distance_m, duration_s: route.duration_s,
    checked_at: route.checked_at, source: route.source, title: card.title, reference: card.reference,
    queryId: result.query_id, candidateId: card.candidate_id, expiresAt: result.expires_at, geometry: line(route.geometry) };
}
