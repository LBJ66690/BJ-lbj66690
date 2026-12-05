import type { MapSearchPlace, Marker, Options, Selection } from "../../../react-app/src/workbenches/map/mapData";

type SearchStatus = "idle" | "loading" | "ok" | "empty" | "error" | "timeout" | "unavailable" | "invalid";
type RawClick = { id: number; longitude: number; latitude: number; status: "loading" | "ready" | "failed";
  address?: { formatted_address: string } | null };
export type MapFrame = {
  sendSearchRequest?: (keyword: string) => void;
  resetSearch?: () => void;
  selectPlace?: (id: string) => void;
  cancelClick?: () => void;
  update: (selection: Selection<Marker>, coordinates?: [number, number][] | null) => void;
  destroy: () => void;
};

export function mapFrame(canvas: HTMLElement, status: HTMLElement, config: Options["map_config"],
  onPick: (id: string) => void, onResults: (status: SearchStatus, places: MapSearchPlace[]) => void,
  onSelected: (id: string) => void, onClick: (place: RawClick | null) => void, initialPlaces?: MapSearchPlace[],
  loadAccess?: (signal: AbortSignal) => Promise<{ key: string; grant: string }>): MapFrame;
