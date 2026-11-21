import { CATEGORY_LABELS, type MapDestination, type MapHotspot, type SpotCategory } from '../types/atlas';

export const MIN_ZOOM = 1;
export const MAX_ZOOM = 2.4;

export function clampZoom(zoom: number): number {
  if (Number.isNaN(zoom)) return MIN_ZOOM;
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, Math.round(zoom * 100) / 100));
}

/**
 * Computes percentage pan offsets (tx%, ty%) to center a given hotspot (x%, y%)
 * inside the zoomed viewport, clamped so edges never reveal empty canvas space.
 */
export function computeFocusPan(
  xPercent: number,
  yPercent: number,
  zoom: number,
): { tx: number; ty: number } {
  const safeZoom = clampZoom(zoom);
  if (safeZoom <= 1) {
    return { tx: 0, ty: 0 };
  }
  const maxOffset = ((safeZoom - 1) / (2 * safeZoom)) * 100;
  const rawTx = 50 - xPercent;
  const rawTy = 50 - yPercent;
  const tx = Math.max(-maxOffset, Math.min(maxOffset, rawTx));
  const ty = Math.max(-maxOffset, Math.min(maxOffset, rawTy));
  return {
    tx: Math.round(tx * 100) / 100,
    ty: Math.round(ty * 100) / 100,
  };
}

export function clampPan(
  tx: number,
  ty: number,
  zoom: number,
): { tx: number; ty: number } {
  const safeZoom = clampZoom(zoom);
  if (safeZoom <= 1) return { tx: 0, ty: 0 };
  const maxOffset = ((safeZoom - 1) / (2 * safeZoom)) * 100;
  return {
    tx: Math.max(-maxOffset, Math.min(maxOffset, tx)),
    ty: Math.max(-maxOffset, Math.min(maxOffset, ty)),
  };
}

export function filterSpots(
  spots: MapHotspot[],
  category: SpotCategory | 'all',
  query: string,
): MapHotspot[] {
  const normalizedQuery = query.trim().toLowerCase();
  return spots.filter((spot) => {
    if (category !== 'all' && spot.category !== category) {
      return false;
    }
    if (!normalizedQuery) return true;
    const haystack = [
      spot.name,
      spot.subtitle,
      spot.description,
      spot.locationHint,
      ...spot.highlights,
    ]
      .join(' ')
      .toLowerCase();
    return haystack.includes(normalizedQuery);
  });
}

export function toggleIdInList(ids: string[], targetId: string): string[] {
  if (ids.includes(targetId)) {
    return ids.filter((id) => id !== targetId);
  }
  return [...ids, targetId];
}

export function getAdjacentSpot(
  spots: MapHotspot[],
  currentId: string | null,
  direction: 'prev' | 'next',
): MapHotspot | null {
  if (spots.length === 0) return null;
  if (!currentId) return spots[0];
  const index = spots.findIndex((s) => s.id === currentId);
  if (index === -1) return spots[0];
  const delta = direction === 'next' ? 1 : -1;
  const nextIndex = (index + delta + spots.length) % spots.length;
  return spots[nextIndex];
}

export function getCityProgress(
  destination: MapDestination,
  visitedIds: string[],
): { visited: number; total: number; percent: number } {
  const primarySpots = destination.editions[0]?.spots ?? [];
  const total = primarySpots.length;
  if (total === 0) return { visited: 0, total: 0, percent: 0 };
  const visitedSet = new Set(visitedIds);
  const visited = primarySpots.filter((s) => visitedSet.has(s.id)).length;
  return {
    visited,
    total,
    percent: Math.round((visited / total) * 100),
  };
}

export function countByCategory(spots: MapHotspot[]): Record<SpotCategory | 'all', number> {
  const counts: Record<SpotCategory | 'all', number> = {
    all: spots.length,
    landmark: 0,
    shop: 0,
    food: 0,
    transit: 0,
  };
  for (const spot of spots) {
    counts[spot.category] += 1;
  }
  return counts;
}

export interface SavedSpotEntry {
  destination: MapDestination;
  editionId: string;
  imageUrl: string;
  spot: MapHotspot;
  isVisited: boolean;
}

export function collectSavedEntries(
  destinations: MapDestination[],
  savedIds: string[],
  visitedIds: string[],
): SavedSpotEntry[] {
  const savedSet = new Set(savedIds);
  const visitedSet = new Set(visitedIds);
  const entries: SavedSpotEntry[] = [];

  for (const destination of destinations) {
    for (const edition of destination.editions) {
      for (const spot of edition.spots) {
        if (savedSet.has(spot.id)) {
          entries.push({
            destination,
            editionId: edition.id,
            imageUrl: edition.imageUrl,
            spot,
            isVisited: visitedSet.has(spot.id),
          });
        }
      }
    }
  }
  return entries;
}

export function formatItineraryText(
  destinations: MapDestination[],
  savedIds: string[],
  visitedIds: string[],
): string {
  const entries = collectSavedEntries(destinations, savedIds, visitedIds);
  if (entries.length === 0) {
    return '我的贵州逛吃清单暂未添加点位。';
  }

  const grouped = new Map<string, SavedSpotEntry[]>();
  for (const entry of entries) {
    const key = `${entry.destination.region} · ${entry.destination.title}`;
    const list = grouped.get(key) ?? [];
    list.push(entry);
    grouped.set(key, list);
  }

  const lines: string[] = ['【黔游手绘志 · 我的贵州逛吃清单】', ''];
  for (const [cityHeader, list] of grouped.entries()) {
    lines.push(`■ ${cityHeader}（共 ${list.length} 处）`);
    for (const item of list) {
      const status = item.isVisited ? '[已打卡]' : '[待探索]';
      lines.push(
        `  ${status} ${item.spot.name}（${CATEGORY_LABELS[item.spot.category]}）— ${item.spot.priceOrTicket} · ${item.spot.locationHint}`,
      );
    }
    lines.push('');
  }
  return lines.join('\n').trim();
}
