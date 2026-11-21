import type { MapDestination } from '../types/atlas';

interface DestinationBarProps {
  destinations: MapDestination[];
  activeId: string;
  onSelect: (id: string) => void;
  visitedIds: string[];
}

const SHORT_TAB_LABELS: Record<string, string> = {
  'guiyang-huaxi': '贵阳·花溪',
  'tongren-zhongnanmen': '铜仁·中南门',
  'qiannan-libo': '黔南·荔波',
  'qiandongnan-zhenyuan': '黔东南·镇远',
  'zunyi-oldtown': '遵义·老城',
  'qianxinan-wanfenglin': '兴义·万峰林',
  'anshun-gufujie': '安顺·顾府街',
  'liupanshui-shuicheng': '六盘水·水城',
  'bijie-zhijin': '毕节·织金',
};

export function DestinationBar({
  destinations,
  activeId,
  onSelect,
  visitedIds,
}: DestinationBarProps) {
  const visitedSet = new Set(visitedIds);

  return (
    <div className="bg-[#EFEAE0]/80 border-b border-stone-300/70">
      <div className="max-w-[1440px] mx-auto px-4 sm:px-6 lg:px-8">
        <div
          role="tablist"
          aria-label="选择贵州城市手绘地图"
          className="flex items-center justify-between lg:justify-start gap-1.5 py-2 overflow-x-auto atlas-scroll"
        >
          {destinations.map((dest) => {
            const isActive = dest.id === activeId;
            const primarySpots = dest.editions[0]?.spots ?? [];
            const visitedCount = primarySpots.filter((s) => visitedSet.has(s.id)).length;
            const tabLabel = SHORT_TAB_LABELS[dest.id] ?? dest.cityName;

            return (
              <button
                key={dest.id}
                type="button"
                role="tab"
                aria-selected={isActive}
                onClick={() => onSelect(dest.id)}
                className={`px-3.5 py-1.5 text-xs sm:text-sm font-medium rounded-md transition-colors whitespace-nowrap shrink-0 cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[#193B2D] ${
                  isActive
                    ? 'bg-[#193B2D] text-[#F6F3EC] shadow-xs'
                    : 'text-stone-700 hover:bg-stone-200/80 hover:text-stone-950'
                }`}
              >
                <span>{tabLabel}</span>
                {visitedCount > 0 && (
                  <span
                    className={`ml-1.5 text-[11px] tabular-nums ${
                      isActive ? 'text-[#D8CBB3]' : 'text-[#193B2D]'
                    }`}
                  >
                    {visitedCount}/{primarySpots.length}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}
