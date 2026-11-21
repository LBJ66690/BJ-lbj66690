import {
  ArrowLeft,
  Bookmark,
  BookmarkCheck,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Crosshair,
  Route,
  Search,
  X,
} from 'lucide-react';
import {
  CATEGORY_LABELS,
  type MapDestination,
  type MapEdition,
  type MapHotspot,
} from '../types/atlas';
import { ArtworkCropPreview } from './ArtworkCropPreview';

interface DetailInspectorProps {
  destination: MapDestination;
  edition: MapEdition;
  visibleSpots: MapHotspot[];
  selectedSpot: MapHotspot | null;
  searchQuery: string;
  showRoute: boolean;
  savedIds: string[];
  visitedIds: string[];
  onSearchChange: (q: string) => void;
  onClearFilters: () => void;
  onSelectSpot: (spot: MapHotspot) => void;
  onCloseSpot: () => void;
  onStepSpot: (direction: 'prev' | 'next') => void;
  onFocusSpotOnMap: (spot: MapHotspot) => void;
  onToggleSave: (spotId: string) => void;
  onToggleVisited: (spotId: string) => void;
  onToggleRoute: () => void;
}

const CATEGORY_TEXT_COLOR: Record<MapHotspot['category'], string> = {
  landmark: 'text-[#193B2D]',
  shop: 'text-[#B8421B]',
  food: 'text-[#9A5B13]',
  transit: 'text-[#1D4478]',
};

export function DetailInspector({
  destination,
  edition,
  visibleSpots,
  selectedSpot,
  searchQuery,
  showRoute,
  savedIds,
  visitedIds,
  onSearchChange,
  onClearFilters,
  onSelectSpot,
  onCloseSpot,
  onStepSpot,
  onFocusSpotOnMap,
  onToggleSave,
  onToggleVisited,
  onToggleRoute,
}: DetailInspectorProps) {
  const savedSet = new Set(savedIds);
  const visitedSet = new Set(visitedIds);

  if (selectedSpot) {
    const isSaved = savedSet.has(selectedSpot.id);
    const isVisited = visitedSet.has(selectedSpot.id);
    const currentIndex = visibleSpots.findIndex((s) => s.id === selectedSpot.id);

    return (
      <aside
        aria-label={`点位详情：${selectedSpot.name}`}
        className="bg-[#FBF9F5] border border-stone-300/80 rounded-lg flex flex-col overflow-hidden"
      >
        {/* Top Action Strip */}
        <div className="flex items-center justify-between gap-2 px-5 py-3 border-b border-stone-200/90 bg-[#F6F3EC]/70">
          <button
            type="button"
            onClick={onCloseSpot}
            className="inline-flex items-center gap-1.5 text-xs font-medium text-stone-600 hover:text-stone-950 transition-colors cursor-pointer"
          >
            <ArrowLeft className="w-3.5 h-3.5" aria-hidden="true" />
            <span>返回全图目录</span>
          </button>

          <div className="flex items-center gap-1">
            {currentIndex >= 0 && (
              <span className="text-[11px] tabular-nums text-stone-500 mr-1.5">
                {currentIndex + 1} / {visibleSpots.length}
              </span>
            )}
            <button
              type="button"
              onClick={() => onStepSpot('prev')}
              aria-label="上一个点位"
              className="p-1.5 rounded text-stone-600 hover:text-stone-950 hover:bg-stone-200/70 transition-colors cursor-pointer"
            >
              <ChevronLeft className="w-4 h-4" aria-hidden="true" />
            </button>
            <button
              type="button"
              onClick={() => onStepSpot('next')}
              aria-label="下一个点位"
              className="p-1.5 rounded text-stone-600 hover:text-stone-950 hover:bg-stone-200/70 transition-colors cursor-pointer"
            >
              <ChevronRight className="w-4 h-4" aria-hidden="true" />
            </button>
          </div>
        </div>

        {/* Zoomed Watercolor Artwork Detail Crop */}
        <div className="relative">
          <ArtworkCropPreview
            imageUrl={edition.imageUrl}
            alt={`${selectedSpot.name}手绘地图局部细节`}
            x={selectedSpot.x}
            y={selectedSpot.y}
            scale={selectedSpot.cropScale ?? 3.6}
            className="w-full aspect-[16/8.6]"
          />
          <button
            type="button"
            onClick={() => onFocusSpotOnMap(selectedSpot)}
            className="absolute right-3 bottom-2.5 inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-medium rounded bg-[#1C1917]/85 hover:bg-[#1C1917] text-[#F6F3EC] transition-colors cursor-pointer backdrop-blur-xs"
          >
            <Crosshair className="w-3.5 h-3.5" aria-hidden="true" />
            <span>在图中放大定位</span>
          </button>
        </div>

        {/* Spot Content */}
        <div className="p-4 sm:p-5 flex-1 flex flex-col gap-3.5">
          <div>
            <div className="flex items-center gap-2 text-xs text-stone-500">
              <span className={`font-medium ${CATEGORY_TEXT_COLOR[selectedSpot.category]}`}>
                {CATEGORY_LABELS[selectedSpot.category]}
              </span>
              <span aria-hidden="true">·</span>
              <span>{destination.region}</span>
              {isVisited && (
                <>
                  <span aria-hidden="true">·</span>
                  <span className="text-[#193B2D] font-medium">已打卡</span>
                </>
              )}
            </div>
            <h2 className="font-editorial text-xl sm:text-2xl font-bold text-[#1C1917] mt-1 leading-snug">
              {selectedSpot.name}
            </h2>
            <p className="text-xs sm:text-sm text-stone-600 mt-0.5">{selectedSpot.subtitle}</p>
          </div>

          <p className="text-xs sm:text-sm text-stone-700 leading-relaxed">
            {selectedSpot.description}
          </p>

          {/* Editorial Definition List Metadata */}
          <dl className="divide-y divide-stone-200/80 border-y border-stone-200/80 text-xs sm:text-sm">
            <div className="py-2 grid grid-cols-[68px_1fr] gap-2.5">
              <dt className="text-xs font-medium text-stone-500 pt-0.5">推荐亮点</dt>
              <dd className="text-stone-800 leading-relaxed">
                {selectedSpot.highlights.join(' · ')}
              </dd>
            </div>
            <div className="py-2 grid grid-cols-[68px_1fr] gap-2.5">
              <dt className="text-xs font-medium text-stone-500 pt-0.5">消费门票</dt>
              <dd className="text-stone-800 tabular-nums">{selectedSpot.priceOrTicket}</dd>
            </div>
            <div className="py-2 grid grid-cols-[68px_1fr] gap-2.5">
              <dt className="text-xs font-medium text-stone-500 pt-0.5">建议时段</dt>
              <dd className="text-stone-800 tabular-nums">{selectedSpot.bestTime}</dd>
            </div>
            <div className="py-2 grid grid-cols-[68px_1fr] gap-2.5">
              <dt className="text-xs font-medium text-stone-500 pt-0.5">图面位置</dt>
              <dd className="text-stone-800">{selectedSpot.locationHint}</dd>
            </div>
            <div className="py-2 grid grid-cols-[68px_1fr] gap-2.5">
              <dt className="text-xs font-medium text-stone-500 pt-0.5">本地贴士</dt>
              <dd className="text-stone-700 leading-relaxed">{selectedSpot.insiderTip}</dd>
            </div>
          </dl>

          {/* Interactive Actions */}
          <div className="grid grid-cols-2 gap-2.5 pt-0.5 mt-auto">
            <button
              type="button"
              onClick={() => onToggleSave(selectedSpot.id)}
              aria-pressed={isSaved}
              className={`inline-flex items-center justify-center gap-1.5 px-3.5 py-2.5 text-xs sm:text-sm font-medium rounded-md transition-colors whitespace-nowrap cursor-pointer ${
                isSaved
                  ? 'bg-[#B8421B] text-[#FBF9F5] hover:bg-[#9C3513]'
                  : 'bg-[#193B2D] text-[#FBF9F5] hover:bg-[#132E23]'
              }`}
            >
              {isSaved ? (
                <BookmarkCheck className="w-4 h-4 shrink-0" aria-hidden="true" />
              ) : (
                <Bookmark className="w-4 h-4 shrink-0" aria-hidden="true" />
              )}
              <span>{isSaved ? '已在逛吃清单' : '加入逛吃清单'}</span>
            </button>

            <button
              type="button"
              onClick={() => onToggleVisited(selectedSpot.id)}
              aria-pressed={isVisited}
              className={`inline-flex items-center justify-center gap-1.5 px-3.5 py-2.5 text-xs sm:text-sm font-medium rounded-md border transition-colors whitespace-nowrap cursor-pointer ${
                isVisited
                  ? 'bg-[#EFEAE0] text-[#193B2D] border-[#193B2D]/40 hover:bg-[#E7E0D2]'
                  : 'bg-[#FBF9F5] text-stone-700 border-stone-300 hover:bg-stone-100'
              }`}
            >
              <CheckCircle2 className="w-4 h-4 shrink-0" aria-hidden="true" />
              <span>{isVisited ? '已打卡完成' : '标记已打卡'}</span>
            </button>
          </div>
        </div>
      </aside>
    );
  }

  // Overview & Directory Mode
  return (
    <aside
      aria-label={`${destination.title}导览目录`}
      className="bg-[#FBF9F5] border border-stone-300/80 rounded-lg flex flex-col overflow-hidden"
    >
      {/* City Curatorial Header */}
      <div className="p-5 border-b border-stone-200/80">
        <div className="flex items-center gap-2 text-xs text-stone-500">
          <span className="font-medium text-[#193B2D]">{destination.region}</span>
          <span aria-hidden="true">·</span>
          <span>{destination.bestSeason}</span>
        </div>
        <h1 className="font-editorial text-2xl font-bold text-[#1C1917] mt-1.5">
          {destination.title}
        </h1>
        <p className="text-xs sm:text-sm text-stone-600 mt-2 leading-relaxed">
          {destination.intro}
        </p>

        {/* Quick Curated Route Toggle Card */}
        <div className="mt-4 pt-3.5 border-t border-stone-200/75 flex items-center justify-between gap-3">
          <div className="min-w-0">
            <div className="text-xs font-medium text-[#193B2D] truncate">
              {edition.route.title}
            </div>
            <div className="text-[11px] text-stone-500 mt-0.5 tabular-nums">
              串联 {edition.route.stopIds.length} 处地标 · {edition.route.duration}
            </div>
          </div>
          <button
            type="button"
            onClick={onToggleRoute}
            aria-pressed={showRoute}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-md border transition-colors whitespace-nowrap shrink-0 cursor-pointer ${
              showRoute
                ? 'bg-[#193B2D] text-[#FBF9F5] border-[#193B2D]'
                : 'bg-[#F6F3EC] text-stone-800 border-stone-300 hover:border-stone-400'
            }`}
          >
            <Route className="w-3.5 h-3.5" aria-hidden="true" />
            <span>{showRoute ? '隐藏路线' : '显示路线'}</span>
          </button>
        </div>
      </div>

      {/* Search within current map */}
      <div className="px-5 py-3 border-b border-stone-200/80 bg-[#F6F3EC]/50">
        <label htmlFor="map-spot-search" className="sr-only">
          搜索当前地图中的景点、老店或美食
        </label>
        <div className="relative">
          <Search
            className="w-4 h-4 text-stone-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
            aria-hidden="true"
          />
          <input
            id="map-spot-search"
            type="text"
            value={searchQuery}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="搜索当前地图景点、老店或美食..."
            className="w-full pl-9 pr-8 py-2 text-xs sm:text-sm bg-[#FBF9F5] border border-stone-300/90 rounded-md text-stone-900 placeholder:text-stone-400 focus:outline-none focus:border-[#193B2D]"
          />
          {searchQuery && (
            <button
              type="button"
              onClick={() => onSearchChange('')}
              aria-label="清空搜索关键词"
              className="absolute right-2.5 top-1/2 -translate-y-1/2 text-stone-400 hover:text-stone-700 cursor-pointer"
            >
              <X className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          )}
        </div>
      </div>

      {/* Spot Index List */}
      <div className="flex-1 overflow-y-auto atlas-scroll max-h-[420px] lg:max-h-[460px]">
        <div className="px-5 py-2.5 flex items-center justify-between text-[11px] text-stone-500 border-b border-stone-200/60">
          <span>点击左侧地图圆点或下方索引查看详情</span>
          <span className="tabular-nums">共 {visibleSpots.length} 处</span>
        </div>

        {visibleSpots.length === 0 ? (
          <div className="px-5 py-10 text-center">
            <p className="text-sm text-stone-600">当前筛选条件下暂无匹配点位</p>
            <button
              type="button"
              onClick={onClearFilters}
              className="mt-3 px-3.5 py-1.5 text-xs font-medium text-[#193B2D] border border-[#193B2D]/30 rounded-md hover:bg-[#EFEAE0] transition-colors cursor-pointer"
            >
              重置筛选条件
            </button>
          </div>
        ) : (
          <ul className="divide-y divide-stone-200/70">
            {visibleSpots.map((spot) => {
              const isSaved = savedSet.has(spot.id);
              const isVisited = visitedSet.has(spot.id);
              return (
                <li key={spot.id}>
                  <button
                    type="button"
                    onClick={() => onSelectSpot(spot)}
                    className="w-full text-left px-5 py-3 hover:bg-[#EFEAE0]/70 transition-colors flex items-start justify-between gap-3 cursor-pointer focus-visible:outline-2 focus-visible:outline-inset focus-visible:outline-[#193B2D]"
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="font-medium text-sm text-[#1C1917] truncate">
                          {spot.name}
                        </span>
                        {isVisited && (
                          <span className="text-[11px] text-[#193B2D] font-medium shrink-0">
                            已打卡
                          </span>
                        )}
                        {isSaved && (
                          <span className="text-[11px] text-[#B8421B] font-medium shrink-0">
                            已收藏
                          </span>
                        )}
                      </div>
                      <p className="text-xs text-stone-500 truncate mt-0.5">{spot.subtitle}</p>
                      <div className="flex items-center gap-1.5 text-[11px] text-stone-500 mt-1">
                        <span className={`font-medium ${CATEGORY_TEXT_COLOR[spot.category]}`}>
                          {CATEGORY_LABELS[spot.category]}
                        </span>
                        <span aria-hidden="true">·</span>
                        <span className="tabular-nums">{spot.priceOrTicket}</span>
                      </div>
                    </div>
                    <ChevronRight
                      className="w-4 h-4 text-stone-400 shrink-0 mt-1"
                      aria-hidden="true"
                    />
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </aside>
  );
}
