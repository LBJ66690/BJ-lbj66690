import { MAPS_PART_1 } from './mapsPart1';
import { MAPS_PART_2 } from './mapsPart2';
import type { MapDestination, MapHotspot } from '../types/atlas';

export const GUIZHOU_MAPS: MapDestination[] = [...MAPS_PART_1, ...MAPS_PART_2];

export interface FoodCatalogItem {
  destinationId: string;
  editionId: string;
  region: string;
  cityName: string;
  mapTitle: string;
  imageUrl: string;
  spot: MapHotspot;
}

export function getAllFoodItems(): FoodCatalogItem[] {
  const items: FoodCatalogItem[] = [];
  for (const dest of GUIZHOU_MAPS) {
    // Use primary edition for each city so there are no duplicate food cards
    const primary = dest.editions[0];
    if (!primary) continue;
    for (const spot of primary.spots) {
      if (spot.category === 'food' || spot.category === 'shop') {
        items.push({
          destinationId: dest.id,
          editionId: primary.id,
          region: dest.region,
          cityName: dest.cityName,
          mapTitle: dest.title,
          imageUrl: primary.imageUrl,
          spot,
        });
      }
    }
  }
  return items;
}
