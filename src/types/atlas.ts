export type SpotCategory = 'landmark' | 'shop' | 'food' | 'transit';

export type AppView = 'map' | 'foods' | 'gallery';

export interface MapHotspot {
  id: string;
  name: string;
  subtitle: string;
  category: SpotCategory;
  /** Horizontal position in percent (0..100) relative to map artwork width */
  x: number;
  /** Vertical position in percent (0..100) relative to map artwork height */
  y: number;
  /** Optional zoom factor for artwork vignette crop preview (default 3.4) */
  cropScale?: number;
  description: string;
  highlights: string[];
  priceOrTicket: string;
  bestTime: string;
  locationHint: string;
  insiderTip: string;
}

export interface WalkingRoute {
  title: string;
  duration: string;
  summary: string;
  stopIds: string[];
}

export interface MapEdition {
  id: string;
  label: string;
  imageUrl: string;
  aspectWidth: number;
  aspectHeight: number;
  scaleNote: string;
  spots: MapHotspot[];
  route: WalkingRoute;
}

export interface MapDestination {
  id: string;
  region: string;
  cityName: string;
  title: string;
  tagline: string;
  intro: string;
  bestSeason: string;
  editions: MapEdition[];
}

export const CATEGORY_LABELS: Record<SpotCategory | 'all', string> = {
  all: '全部点位',
  landmark: '景点街区',
  shop: '吃喝老店',
  food: '本地风味',
  transit: '交通水系',
};
