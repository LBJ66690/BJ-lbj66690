import { useRef, useState } from 'react';
import {
  Bookmark,
  Check,
  Eye,
  EyeOff,
  Minus,
  Plus,
  RotateCcw,
  Route,
  Utensils,
  Landmark,
  Store,
  Compass,
} from 'lucide-react';
import {
  CATEGORY_LABELS,
  type MapDestination,
  type MapEdition,
  type MapHotspot,
  type SpotCategory,
} from '../types/atlas';
import { clampPan, clampZoom, countByCategory } from '../utils/atlas';

interface InteractiveMapCanvasProps {
  destination: MapDestination;
  edition: MapEdition;
  visibleSpots: MapHotspot[];
  selectedSpotId: string | null;
  activeCategory: SpotCategory | 'all';
  showPins: boolean;
  showRoute: boolean;
  zoom: number;
  pan: { tx: number; ty: number };
  savedIds: string[];
  visitedIds: string[];
  onSelectSpot: (spot: MapHotspot) => void;
  onChangeCategory: (category: SpotCategory | 'all') => void;
  onChangeEdition: (editionId: string) => void;
  onTogglePins: () => void;
  onToggleRoute: () => void;
  onZoomChange: (nextZoom: number, nextPan?: { tx: number; ty: number }) => void;
  onResetView: () => void;
}

const CATEGORY_COLORS: Record<
  SpotCategory,
  { bg: string; ring: string; hoverRing: string; text: string }
> = {
  landmark: {
    bg: 'bg-[#193B2D]',
    ring: 'ring-[#193B2D]/30',
    hoverRing: 'hover:ring-[#193B2D]/50',
    text: 'text-[#193B2D]',
  },
  shop: {
    bg: 'bg-[#B8421B]',
    ring: 'ring-[#B8421B]/30',
    hoverRing: 'hover:ring-[#B8421B]/50',
    text: 'text-[#B8421B]',
  },
  food: {
    bg: 'bg-[#9A5B13]',
    ring: 'ring-[#9A5B13]/30',
    hoverRing: 'hover:ring-[#9A5B13]/50',
    text: 'text-[#9A5B13]',
  },
  transit: {
    bg: 'bg-[#1D4478]',
    ring: 'ring-[#1D4478]/30',
    hoverRing: 'hover:ring-[#1D4478]/50',
    text: 'text-[#1D4478]',
  },
};

function CategoryIcon({ category }: { category: SpotCategory }) {
  switch (category) {
    case 'landmark':
      return <Landmark className="w-3 h-3" aria-hidden="true" />;
    case 'shop':
      return <Store className="w-3 h-3" aria-hidden="true" />;
    case 'food':
      return <Utensils className="w-3 h-3" aria-hidden="true" />;
    case 'transit':
      return <Compass className="w-3 h-3" aria-hidden="true" />;
  }
}

export function InteractiveMapCanvas({
  destination,
  edition,
  visibleSpots,
  selectedSpotId,
  activeCategory,
  showPins,
  showRoute,
  zoom,
  pan,
  savedIds,
  visitedIds,
  onSelectSpot,
  onChangeCategory,
  onChangeEdition,
  onTogglePins,
  onToggleRoute,
  onZoomChange,
  onResetView,
}: InteractiveMapCanvasProps) {
  const stageRef = useRef<HTMLDivElement | null>(null);
  const [hoveredSpotId, setHoveredSpotId] = useState<string | null>(null);
  const [imgError, setImgError] = useState(false);
  const [dragging, setDragging] = useState(false);
  const dragStartRef = useRef<{
    clientX: number;
    clientY: number;
    startTx: number;
    startTy: number;
  } | null>(null);

  const counts = countByCategory(edition.spots);
  const savedSet = new Set(savedIds);
  const visitedSet = new Set(visitedIds);

  const routeStops = edition.route.stopIds
    .map((id) => edition.spots.find((s) => s.id === id))
    .filter((s): s is MapHotspot => Boolean(s));

  const routeOrderMap = new Map<string, number>();
  routeStops.forEach((spot, index) => {
    routeOrderMap.set(spot.id, index + 1);
  });

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (zoom <= 1) return;
    if ((e.target as HTMLElement).closest('button')) return;
    setDragging(true);
    dragStartRef.current = {
      clientX: e.clientX,
      clientY: e.clientY,
      startTx: pan.tx,
      startTy: pan.ty,
    };
    e.currentTarget.setPointerCapture(e.pointerId);
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!dragging || !dragStartRef.current || !stageRef.current) return;
    const rect = stageRef.current.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;

    const dxPercent = ((e.clientX - dragStartRef.current.clientX) / rect.width) * (100 / zoom);
    const dyPercent = ((e.clientY - dragStartRef.current.clientY) / rect.height) * (100 / zoom);

    const nextPan = clampPan(
      dragStartRef.current.startTx + dxPercent,
      dragStartRef.current.startTy + dyPercent,
      zoom,
    );
    onZoomChange(zoom, nextPan);
  };

  const handlePointerUp = () => {
    setDragging(false);
    dragStartRef.current = null;
  };

  const handleWheel = (e: React.WheelEvent<HTMLDivElement>) => {
    if (!e.ctrlKey && !e.metaKey && zoom === 1 && e.deltaY > 0) return;
    e.preventDefault();
    const delta = e.deltaY < 0 ? 0.2 : -0.2;
    const nextZoom = clampZoom(zoom + delta);
    const nextPan = clampPan(pan.tx, pan.ty, nextZoom);
    onZoomChange(nextZoom, nextPan);
  };

  const filterKeys: Array<SpotCategory | 'all'> = ['all', 'landmark', 'shop', 'food', 'transit'];

  return (
    <section aria-label={`${destination.title}互动地图区域`} className="flex flex-col gap-3">
      {/* Map Utility Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2.5 pb-1">
        {/* Category Filter Buttons */}
        <div
          role="group"
          aria-label="按类别筛选地图点位"
          className="flex items-center gap-1 p-1 bg-[#EAE4D7] rounded-lg overflow-x-auto atlas-scroll"
        >
          {filterKeys.map((cat) => {
            const count = counts[cat];
            if (cat !== 'all' && count === 0) return null;
            const active = activeCategory === cat;
            return (
              <button
                key={cat}
                type="button"
                onClick={() => onChangeCategory(cat)}
                aria-pressed={active}
                className={`px-2.5 py-1.5 text-xs font-medium rounded-md transition-colors whitespace-nowrap shrink-0 cursor-pointer focus-visible:outline-2 focus-visible:outline-[#193B2D] ${
                  active
                    ? 'bg-[#FBF9F5] text-[#1C1917] shadow-xs'
                    : 'text-stone-600 hover:text-stone-950'
                }`}
              >
                {CATEGORY_LABELS[cat]}
                <span className="ml-1 text-[11px] tabular-nums text-stone-500">
                  {count}
                </span>
              </button>
            );
          })}
        </div>

        {/* Right Controls: Edition Switcher + Route + Pin Visibility + Zoom */}
        <div className="flex flex-wrap items-center gap-2">
          {destination.editions.length > 1 && (
            <div
              role="group"
              aria-label="切换地图视角"
              className="flex items-center gap-1 p-1 bg-[#EAE4D7] rounded-lg"
            >
              {destination.editions.map((ed) => {
                const isCurrent = ed.id === edition.id;
                return (
                  <button
                    key={ed.id}
                    type="button"
                    onClick={() => {
                      setImgError(false);
                      onChangeEdition(ed.id);
                    }}
                    aria-pressed={isCurrent}
                    className={`px-2.5 py-1 text-xs font-medium rounded-md transition-colors whitespace-nowrap shrink-0 cursor-pointer ${
                      isCurrent
                        ? 'bg-[#193B2D] text-[#F6F3EC]'
                        : 'text-stone-700 hover:text-stone-950'
                    }`}
                  >
                    {ed.label}
                  </button>
                );
              })}
            </div>
          )}

          <button
            type="button"
            onClick={onToggleRoute}
            aria-pressed={showRoute}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-md border transition-colors whitespace-nowrap shrink-0 cursor-pointer ${
              showRoute
                ? 'bg-[#193B2D] text-[#F6F3EC] border-[#193B2D]'
                : 'bg-[#FBF9F5] text-stone-700 border-stone-300 hover:border-stone-400'
            }`}
          >
            <Route className="w-3.5 h-3.5" aria-hidden="true" />
            <span>推荐路线</span>
          </button>

          <button
            type="button"
            onClick={onTogglePins}
            aria-pressed={showPins}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-md border transition-colors whitespace-nowrap shrink-0 cursor-pointer ${
              showPins
                ? 'bg-[#FBF9F5] text-stone-800 border-stone-300 hover:border-stone-400'
                : 'bg-[#EAE4D7] text-stone-600 border-stone-300/80'
            }`}
          >
            {showPins ? (
              <Eye className="w-3.5 h-3.5" aria-hidden="true" />
            ) : (
              <EyeOff className="w-3.5 h-3.5" aria-hidden="true" />
            )}
            <span>{showPins ? '标注常显' : '沉浸看图'}</span>
          </button>

          <div
            role="group"
            aria-label="地图缩放控制"
            className="inline-flex items-center bg-[#FBF9F5] border border-stone-300 rounded-md overflow-hidden"
          >
            <button
              type="button"
              onClick={() => {
                const next = clampZoom(zoom - 0.3);
                onZoomChange(next, clampPan(pan.tx, pan.ty, next));
              }}
              disabled={zoom <= 1}
              aria-label="缩小地图"
              className="p-1.5 text-stone-700 hover:bg-stone-100 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
            >
              <Minus className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
            <span className="px-2 text-xs font-medium tabular-nums text-stone-700 min-w-[46px] text-center select-none">
              {Math.round(zoom * 100)}%
            </span>
            <button
              type="button"
              onClick={() => {
                const next = clampZoom(zoom + 0.3);
                onZoomChange(next, clampPan(pan.tx, pan.ty, next));
              }}
              disabled={zoom >= 2.4}
              aria-label="放大地图"
              className="p-1.5 text-stone-700 hover:bg-stone-100 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
            >
              <Plus className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
            {zoom > 1 && (
              <button
                type="button"
                onClick={onResetView}
                aria-label="重置地图视图"
                className="p-1.5 text-stone-700 hover:bg-stone-100 border-l border-stone-200 cursor-pointer"
              >
                <RotateCcw className="w-3.5 h-3.5" aria-hidden="true" />
              </button>
            )}
          </div>
        </div>
      </div>

      {/* Walking Route Summary Bar (placed cleanly outside artwork so it never covers dishes/legends) */}
      {showRoute && (
        <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 bg-[#FBF9F5] border border-[#193B2D]/25 rounded-md text-xs">
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 min-w-0">
            <span className="font-editorial text-sm font-semibold text-[#193B2D] whitespace-nowrap">
              {edition.route.title}
            </span>
            <span className="text-stone-400" aria-hidden="true">·</span>
            <span className="text-stone-600">{edition.route.summary}</span>
          </div>
          <span className="text-[11px] font-medium text-[#193B2D] tabular-nums whitespace-nowrap shrink-0">
            共 {routeStops.length} 站 · {edition.route.duration}
          </span>
        </div>
      )}

      {/* Archival Map Frame */}
      <div
        ref={stageRef}
        data-testid="interactive-map-stage"
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={handlePointerUp}
        onWheel={handleWheel}
        onDoubleClick={onResetView}
        className={`relative w-full overflow-hidden rounded-lg border border-stone-300/90 bg-[#EFEAE0] shadow-sm select-none ${
          zoom > 1 ? (dragging ? 'cursor-grabbing' : 'cursor-grab') : 'cursor-default'
        }`}
        style={{
          aspectRatio: `${edition.aspectWidth} / ${edition.aspectHeight}`,
        }}
      >
        <div
          className="relative w-full h-full will-change-transform"
          style={{
            transform: `scale(${zoom}) translate(${pan.tx}%, ${pan.ty}%)`,
            transition: dragging ? 'none' : 'transform 260ms cubic-bezier(0.16, 1, 0.3, 1)',
          }}
        >
          {imgError ? (
            <div className="w-full h-full flex flex-col items-center justify-center bg-[#EBE5D9] text-stone-600 p-8 text-center">
              <Compass className="w-10 h-10 mb-3 text-[#193B2D]/60" aria-hidden="true" />
              <p className="font-editorial text-lg text-stone-800">{destination.title}</p>
              <p className="text-xs text-stone-500 mt-1">手绘底图暂未加载，点位标注仍可交互浏览</p>
            </div>
          ) : (
            <img
              key={edition.imageUrl}
              src={edition.imageUrl}
              alt={`${destination.region} ${destination.title}（${edition.label}）`}
              referrerPolicy="no-referrer"
              onError={() => setImgError(true)}
              draggable={false}
              className="w-full h-full object-cover block"
            />
          )}

          {/* Optional Walking Route SVG Overlay */}
          {showRoute && routeStops.length >= 2 && (
            <svg
              viewBox="0 0 100 100"
              preserveAspectRatio="none"
              className="pointer-events-none absolute inset-0 w-full h-full z-10"
              aria-hidden="true"
            >
              <polyline
                fill="none"
                stroke="#FBF9F5"
                strokeWidth="0.95"
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeOpacity="0.9"
                points={routeStops.map((s) => `${s.x},${s.y}`).join(' ')}
              />
              <polyline
                fill="none"
                stroke="#193B2D"
                strokeWidth="0.46"
                strokeDasharray="1.4 0.9"
                strokeLinecap="round"
                strokeLinejoin="round"
                points={routeStops.map((s) => `${s.x},${s.y}`).join(' ')}
              />
            </svg>
          )}

          {/* Interactive Hotspot Buttons (Generous 36px hit target, minimal visual footprint so hand-drawn labels stay legible) */}
          {visibleSpots.map((spot) => {
            const isSelected = spot.id === selectedSpotId;
            const isHovered = spot.id === hoveredSpotId;
            const isSaved = savedSet.has(spot.id);
            const isVisited = visitedSet.has(spot.id);
            const routeIndex = showRoute ? routeOrderMap.get(spot.id) : undefined;
            const style = CATEGORY_COLORS[spot.category];
            const counterScale = 1 / Math.sqrt(zoom);
            const tooltipBelow = spot.y < 22;

            return (
              <div
                key={spot.id}
                className="absolute"
                style={{
                  left: `${spot.x}%`,
                  top: `${spot.y}%`,
                  transform: `translate(-50%, -50%) scale(${counterScale})`,
                  zIndex: isSelected ? 40 : isHovered ? 35 : routeIndex ? 28 : 20,
                }}
              >
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    onSelectSpot(spot);
                  }}
                  onMouseEnter={() => setHoveredSpotId(spot.id)}
                  onMouseLeave={() => setHoveredSpotId((cur) => (cur === spot.id ? null : cur))}
                  onFocus={() => setHoveredSpotId(spot.id)}
                  onBlur={() => setHoveredSpotId((cur) => (cur === spot.id ? null : cur))}
                  aria-label={`查看详情：${spot.name}（${CATEGORY_LABELS[spot.category]}）`}
                  aria-pressed={isSelected}
                  className="group relative flex items-center justify-center w-9 h-9 rounded-full cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-[#193B2D]"
                >
                  {/* Visual Marker Core */}
                  {isSelected ? (
                    <span
                      className={`flex items-center justify-center w-7 h-7 rounded-full ${style.bg} text-[#FBF9F5] ring-3 ring-[#FBF9F5] shadow-lg transition-transform duration-150 scale-105`}
                    >
                      {routeIndex ? (
                        <span className="text-[11px] font-bold tabular-nums leading-none">
                          {routeIndex}
                        </span>
                      ) : isVisited ? (
                        <Check className="w-3.5 h-3.5 stroke-[2.6]" aria-hidden="true" />
                      ) : (
                        <CategoryIcon category={spot.category} />
                      )}
                    </span>
                  ) : routeIndex ? (
                    <span className="flex items-center justify-center w-5.5 h-5.5 -translate-y-3 rounded-full bg-[#193B2D] text-[#FBF9F5] ring-2 ring-[#FBF9F5] shadow-md text-[10px] font-bold tabular-nums leading-none transition-transform duration-150 group-hover:scale-115">
                      {routeIndex}
                    </span>
                  ) : showPins ? (
                    <span
                      className={`flex items-center justify-center rounded-full transition-all duration-150 shadow-md ring-2 ring-[#FBF9F5]/95 ${
                        isHovered
                          ? `w-6 h-6 ${style.bg} text-[#FBF9F5]`
                          : isVisited
                            ? `w-4.5 h-4.5 ${style.bg} text-[#FBF9F5]`
                            : `w-3.5 h-3.5 ${style.bg}/95 group-hover:w-6 group-hover:h-6`
                      }`}
                    >
                      {isVisited ? (
                        <Check className="w-2.5 h-2.5 stroke-[3]" aria-hidden="true" />
                      ) : isHovered ? (
                        <CategoryIcon category={spot.category} />
                      ) : null}
                    </span>
                  ) : (
                    <span
                      className={`flex items-center justify-center rounded-full transition-all duration-150 ${
                        isHovered
                          ? `w-6 h-6 ${style.bg} text-[#FBF9F5] ring-2 ring-[#FBF9F5] shadow-md`
                          : 'w-2.5 h-2.5 bg-[#FBF9F5]/25 ring-1 ring-white/50'
                      }`}
                    >
                      {isHovered && <CategoryIcon category={spot.category} />}
                    </span>
                  )}

                  {isSaved && !isSelected && (
                    <span
                      className="absolute top-1 right-1 w-3 h-3 rounded-full bg-[#FBF9F5] text-[#B8421B] flex items-center justify-center shadow-xs ring-1 ring-stone-300"
                      aria-hidden="true"
                    >
                      <Bookmark className="w-2 h-2 fill-current" />
                    </span>
                  )}
                </button>

                {/* Floating Name Label on Hover, Focus, or Active Selection */}
                {(isHovered || isSelected) && (
                  <div
                    role="tooltip"
                    className={`pointer-events-none absolute left-1/2 -translate-x-1/2 px-2.5 py-1 rounded bg-[#1C1917]/95 text-[#F6F3EC] shadow-lg whitespace-nowrap ${
                      tooltipBelow ? 'top-full mt-1' : 'bottom-full mb-1'
                    }`}
                  >
                    <div className="text-xs font-medium leading-tight">{spot.name}</div>
                    <div className="text-[10px] text-stone-300 leading-tight mt-0.5">
                      {CATEGORY_LABELS[spot.category]} · {spot.priceOrTicket}
                    </div>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </div>

      {/* Museum Figure Caption & Category Legend */}
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-stone-500 px-0.5">
        <p className="font-serif italic">
          {destination.region} · {edition.label} · {edition.scaleNote}
        </p>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-stone-600">
          <span className="inline-flex items-center gap-1.5">
            <span className="w-2.5 h-2.5 rounded-full bg-[#193B2D] inline-block" aria-hidden="true" />
            景点街区
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="w-2.5 h-2.5 rounded-full bg-[#B8421B] inline-block" aria-hidden="true" />
            吃喝老店
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="w-2.5 h-2.5 rounded-full bg-[#9A5B13] inline-block" aria-hidden="true" />
            本地风味
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="w-2.5 h-2.5 rounded-full bg-[#1D4478] inline-block" aria-hidden="true" />
            交通水系
          </span>
        </div>
      </div>
    </section>
  );
}
