import { Bookmark } from 'lucide-react';
import type { AppView } from '../types/atlas';

interface TopBarProps {
  activeView: AppView;
  onChangeView: (view: AppView) => void;
  savedCount: number;
  onOpenItinerary: () => void;
}

const NAV_ITEMS: Array<{ id: AppView; label: string }> = [
  { id: 'map', label: '互动地图' },
  { id: 'foods', label: '风味图鉴' },
  { id: 'gallery', label: '九城画册' },
];

export function TopBar({
  activeView,
  onChangeView,
  savedCount,
  onOpenItinerary,
}: TopBarProps) {
  return (
    <header className="sticky top-0 z-30 bg-[#F6F3EC]/95 backdrop-blur-sm border-b border-stone-300/75">
      <div className="max-w-[1440px] mx-auto px-3 sm:px-6 lg:px-8 h-14 sm:h-16 flex items-center justify-between gap-2 sm:gap-8">
        {/* Zone 1: Brand wordmark (single line, clean typography) */}
        <button
          type="button"
          onClick={() => onChangeView('map')}
          className="font-editorial text-base sm:text-xl font-bold tracking-wide text-[#193B2D] whitespace-nowrap shrink-0 cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#193B2D]"
        >
          黔游手绘志
        </button>

        {/* Zone 2: Primary navigation links */}
        <nav aria-label="主导航" className="flex items-center gap-3 sm:gap-8">
          {NAV_ITEMS.map((item) => {
            const isActive = activeView === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onChangeView(item.id)}
                aria-current={isActive ? 'page' : undefined}
                className={`relative py-1 text-xs sm:text-sm font-medium transition-colors whitespace-nowrap shrink-0 cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#193B2D] ${
                  isActive
                    ? 'text-[#193B2D]'
                    : 'text-stone-600 hover:text-stone-900'
                }`}
              >
                {item.label}
                {isActive && (
                  <span
                    className="absolute left-0 right-0 -bottom-[17px] sm:-bottom-[21px] h-[2px] bg-[#193B2D]"
                    aria-hidden="true"
                  />
                )}
              </button>
            );
          })}
        </nav>

        {/* Zone 3: Single Primary Action */}
        <div className="shrink-0">
          <button
            type="button"
            onClick={onOpenItinerary}
            aria-label={`逛吃清单 (${savedCount})`}
            className="inline-flex items-center gap-1.5 sm:gap-2 px-2.5 sm:px-4 py-1.5 sm:py-2 text-xs sm:text-sm font-medium text-[#F6F3EC] bg-[#193B2D] hover:bg-[#132E23] rounded-md transition-colors whitespace-nowrap shrink-0 cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#193B2D]"
          >
            <Bookmark className="w-3.5 h-3.5" aria-hidden="true" />
            <span className="hidden sm:inline">逛吃清单</span>
            <span className="sm:hidden">清单</span>
            <span className="tabular-nums text-[#D8CBB3]">({savedCount})</span>
          </button>
        </div>
      </div>
    </header>
  );
}
