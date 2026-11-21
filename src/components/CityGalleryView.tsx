import { ArrowRight } from 'lucide-react';
import type { MapDestination } from '../types/atlas';
import { getCityProgress } from '../utils/atlas';

interface CityGalleryViewProps {
  destinations: MapDestination[];
  visitedIds: string[];
  onOpenDestination: (destinationId: string, editionId?: string) => void;
}

export function CityGalleryView({
  destinations,
  visitedIds,
  onOpenDestination,
}: CityGalleryViewProps) {
  const totalSpots = destinations.reduce(
    (sum, d) => sum + (d.editions[0]?.spots.length ?? 0),
    0,
  );

  return (
    <main className="max-w-[1440px] mx-auto px-4 sm:px-6 lg:px-8 py-8">
      <div className="pb-6 border-b border-stone-300/75">
        <p className="text-xs text-stone-500">
          贵州全域九地州手绘逛吃图卷 · 共 <span className="tabular-nums">{destinations.length}</span> 座城市 · <span className="tabular-nums">{totalSpots}</span> 处互动点位
        </p>
        <h1 className="font-editorial text-3xl sm:text-4xl font-bold text-[#1C1917] mt-1.5">
          九城手绘地图画册
        </h1>
        <p className="text-sm text-stone-600 mt-2 max-w-2xl leading-relaxed">
          点击任意城市画卷即可进入高精度互动地图模式，支持缩放浏览、点击地标与风味插画查看详情，以及规划个人逛吃路线。
        </p>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6 mt-6">
        {destinations.map((dest, idx) => {
          const primary = dest.editions[0];
          const progress = getCityProgress(dest, visitedIds);
          return (
            <article
              key={dest.id}
              className="bg-[#FBF9F5] border border-stone-300/85 rounded-lg overflow-hidden flex flex-col group"
            >
              <button
                type="button"
                onClick={() => onOpenDestination(dest.id, primary.id)}
                aria-label={`打开${dest.title}`}
                className="relative aspect-[16/11] w-full overflow-hidden bg-[#EBE5D9] text-left cursor-pointer"
              >
                <img
                  src={primary.imageUrl}
                  alt={dest.title}
                  referrerPolicy="no-referrer"
                  className="w-full h-full object-cover transition-transform duration-300 group-hover:scale-[1.03]"
                />
              </button>

              <div className="p-5 flex-1 flex flex-col">
                <div className="flex items-center justify-between text-xs text-stone-500">
                  <span>
                    0{idx + 1}. {dest.region}
                  </span>
                  <span className="tabular-nums">
                    {primary.spots.length} 处互动点位
                  </span>
                </div>
                <h2 className="font-editorial text-xl font-bold text-[#1C1917] mt-1.5">
                  {dest.title}
                </h2>
                <p className="text-xs text-stone-600 mt-1.5 leading-relaxed flex-1">
                  {dest.tagline}
                </p>

                {/* Progress Bar */}
                <div className="mt-4 pt-3 border-t border-stone-200/75">
                  <div className="flex items-center justify-between text-[11px] text-stone-500 mb-1.5">
                    <span>打卡进度</span>
                    <span className="tabular-nums">
                      {progress.visited} / {progress.total}
                    </span>
                  </div>
                  <div className="h-1.5 w-full bg-[#E8E2D6] rounded-full overflow-hidden">
                    <div
                      className="h-full bg-[#193B2D] transition-all duration-300"
                      style={{ width: `${progress.percent}%` }}
                    />
                  </div>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 mt-4">
                  <button
                    type="button"
                    onClick={() => onOpenDestination(dest.id, primary.id)}
                    aria-label={`进入${dest.cityName}互动地图`}
                    className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#193B2D] hover:text-[#10261D] cursor-pointer"
                  >
                    <span>进入地图</span>
                    <ArrowRight className="w-3.5 h-3.5" aria-hidden="true" />
                  </button>

                  {dest.editions.length > 1 && (
                    <button
                      type="button"
                      onClick={() => onOpenDestination(dest.id, dest.editions[1].id)}
                      className="text-xs text-[#B8421B] hover:underline cursor-pointer"
                    >
                      查看{dest.editions[1].label}
                    </button>
                  )}
                </div>
              </div>
            </article>
          );
        })}
      </div>
    </main>
  );
}
