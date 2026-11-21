import { useMemo, useState } from 'react';
import { Bookmark, BookmarkCheck, MapPin, Search, X } from 'lucide-react';
import { getAllFoodItems, GUIZHOU_MAPS } from '../data/guizhouMaps';
import { CATEGORY_LABELS } from '../types/atlas';
import { ArtworkCropPreview } from './ArtworkCropPreview';

interface FoodCatalogViewProps {
  savedIds: string[];
  onToggleSave: (spotId: string) => void;
  onLocateOnMap: (destinationId: string, editionId: string, spotId: string) => void;
}

export function FoodCatalogView({
  savedIds,
  onToggleSave,
  onLocateOnMap,
}: FoodCatalogViewProps) {
  const [cityFilter, setCityFilter] = useState<string>('all');
  const [kindFilter, setKindFilter] = useState<'all' | 'food' | 'shop'>('all');
  const [query, setQuery] = useState('');

  const allItems = useMemo(() => getAllFoodItems(), []);
  const savedSet = new Set(savedIds);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return allItems.filter((item) => {
      if (cityFilter !== 'all' && item.destinationId !== cityFilter) return false;
      if (kindFilter !== 'all' && item.spot.category !== kindFilter) return false;
      if (!q) return true;
      const text = [
        item.spot.name,
        item.spot.subtitle,
        item.spot.description,
        item.region,
        ...item.spot.highlights,
      ]
        .join(' ')
        .toLowerCase();
      return text.includes(q);
    });
  }, [allItems, cityFilter, kindFilter, query]);

  return (
    <main className="max-w-[1440px] mx-auto px-4 sm:px-6 lg:px-8 py-8">
      {/* Editorial Section Header */}
      <div className="flex flex-col md:flex-row md:items-end justify-between gap-4 pb-6 border-b border-stone-300/75">
        <div>
          <p className="text-xs text-stone-500 tracking-wide">
            贵州九城手绘食录 · 共收录 <span className="tabular-nums">{allItems.length}</span> 处风味与老店
          </p>
          <h1 className="font-editorial text-3xl sm:text-4xl font-bold text-[#1C1917] mt-1.5">
            贵州本地风味图鉴
          </h1>
        </div>

        {/* Search & Kind Filter */}
        <div className="flex flex-wrap items-center gap-2.5">
          <div
            role="group"
            aria-label="筛选风味或老店"
            className="flex items-center gap-1 p-1 bg-[#EAE4D7] rounded-lg"
          >
            {(
              [
                { id: 'all', label: '全部风味' },
                { id: 'food', label: '本地特色菜' },
                { id: 'shop', label: '吃喝老店' },
              ] as const
            ).map((tab) => (
              <button
                key={tab.id}
                type="button"
                onClick={() => setKindFilter(tab.id)}
                aria-pressed={kindFilter === tab.id}
                className={`px-3 py-1.5 text-xs font-medium rounded-md transition-colors whitespace-nowrap cursor-pointer ${
                  kindFilter === tab.id
                    ? 'bg-[#FBF9F5] text-[#1C1917] shadow-xs'
                    : 'text-stone-600 hover:text-stone-950'
                }`}
              >
                {tab.label}
              </button>
            ))}
          </div>

          <div className="relative w-full sm:w-64">
            <label htmlFor="food-catalog-search" className="sr-only">
              搜索贵州美食名称或食材
            </label>
            <Search
              className="w-4 h-4 text-stone-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
              aria-hidden="true"
            />
            <input
              id="food-catalog-search"
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜牛肉粉、酸汤、裹卷、烙锅..."
              className="w-full pl-9 pr-8 py-2 text-xs sm:text-sm bg-[#FBF9F5] border border-stone-300 rounded-md text-stone-900 placeholder:text-stone-400 focus:outline-none focus:border-[#193B2D]"
            />
            {query && (
              <button
                type="button"
                onClick={() => setQuery('')}
                aria-label="清空美食搜索"
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-stone-400 hover:text-stone-700 cursor-pointer"
              >
                <X className="w-3.5 h-3.5" aria-hidden="true" />
              </button>
            )}
          </div>
        </div>
      </div>

      {/* City Filter Row */}
      <div
        role="group"
        aria-label="按城市筛选美食"
        className="flex items-center gap-1.5 py-4 overflow-x-auto atlas-scroll"
      >
        <button
          type="button"
          onClick={() => setCityFilter('all')}
          aria-pressed={cityFilter === 'all'}
          className={`px-3 py-1.5 text-xs font-medium rounded-md transition-colors whitespace-nowrap shrink-0 cursor-pointer ${
            cityFilter === 'all'
              ? 'bg-[#193B2D] text-[#FBF9F5]'
              : 'text-stone-700 hover:bg-stone-200/75'
          }`}
        >
          全部九城
        </button>
        {GUIZHOU_MAPS.map((dest) => (
          <button
            key={dest.id}
            type="button"
            onClick={() => setCityFilter(dest.id)}
            aria-pressed={cityFilter === dest.id}
            className={`px-3 py-1.5 text-xs font-medium rounded-md transition-colors whitespace-nowrap shrink-0 cursor-pointer ${
              cityFilter === dest.id
                ? 'bg-[#193B2D] text-[#FBF9F5]'
                : 'text-stone-700 hover:bg-stone-200/75'
            }`}
          >
            {dest.cityName}
          </button>
        ))}
      </div>

      {/* Catalog Grid */}
      {filtered.length === 0 ? (
        <div className="py-16 text-center bg-[#FBF9F5] border border-stone-300/75 rounded-lg mt-2">
          <p className="text-sm text-stone-600">没有找到匹配的贵州风味或老店</p>
          <button
            type="button"
            onClick={() => {
              setCityFilter('all');
              setKindFilter('all');
              setQuery('');
            }}
            className="mt-3 px-4 py-2 text-xs font-medium text-[#193B2D] border border-[#193B2D]/30 rounded-md hover:bg-[#EFEAE0] cursor-pointer"
          >
            查看全部风味
          </button>
        </div>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-5 mt-2">
          {filtered.map((item) => {
            const isSaved = savedSet.has(item.spot.id);
            return (
              <article
                key={item.spot.id}
                className="bg-[#FBF9F5] border border-stone-300/80 rounded-lg overflow-hidden flex flex-col"
              >
                <ArtworkCropPreview
                  imageUrl={item.imageUrl}
                  alt={`${item.spot.name}手绘风味细节`}
                  x={item.spot.x}
                  y={item.spot.y}
                  scale={item.spot.cropScale ?? 3.8}
                  className="w-full aspect-[4/3]"
                />
                <div className="p-4 flex-1 flex flex-col">
                  <div className="flex items-center gap-1.5 text-[11px] text-stone-500">
                    <span className="font-medium text-[#9A5B13]">
                      {CATEGORY_LABELS[item.spot.category]}
                    </span>
                    <span aria-hidden="true">·</span>
                    <span>{item.region}</span>
                  </div>
                  <h2 className="font-editorial text-lg font-bold text-[#1C1917] mt-1">
                    {item.spot.name}
                  </h2>
                  <p className="text-xs text-stone-600 mt-1 line-clamp-2 leading-relaxed">
                    {item.spot.description}
                  </p>
                  <div className="text-xs text-stone-500 tabular-nums mt-3 pt-2.5 border-t border-stone-200/75">
                    {item.spot.priceOrTicket} · {item.spot.bestTime}
                  </div>
                  <div className="flex items-center gap-2 mt-3 pt-1">
                    <button
                      type="button"
                      onClick={() =>
                        onLocateOnMap(item.destinationId, item.editionId, item.spot.id)
                      }
                      className="flex-1 inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-medium bg-[#193B2D] text-[#FBF9F5] hover:bg-[#132E23] rounded-md transition-colors whitespace-nowrap cursor-pointer"
                    >
                      <MapPin className="w-3.5 h-3.5" aria-hidden="true" />
                      <span>在地图中查看</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => onToggleSave(item.spot.id)}
                      aria-label={
                        isSaved
                          ? `将${item.spot.name}移出逛吃清单`
                          : `将${item.spot.name}加入逛吃清单`
                      }
                      aria-pressed={isSaved}
                      className={`p-2 rounded-md border transition-colors cursor-pointer ${
                        isSaved
                          ? 'bg-[#B8421B] text-[#FBF9F5] border-[#B8421B]'
                          : 'bg-[#F6F3EC] text-stone-700 border-stone-300 hover:bg-stone-200/70'
                      }`}
                    >
                      {isSaved ? (
                        <BookmarkCheck className="w-4 h-4" aria-hidden="true" />
                      ) : (
                        <Bookmark className="w-4 h-4" aria-hidden="true" />
                      )}
                    </button>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </main>
  );
}
