import { useState } from 'react';
import {
  Check,
  CheckCircle2,
  Copy,
  MapPin,
  Trash2,
  X,
} from 'lucide-react';
import { CATEGORY_LABELS, type MapDestination } from '../types/atlas';
import { collectSavedEntries, formatItineraryText } from '../utils/atlas';

interface ItineraryDrawerProps {
  isOpen: boolean;
  destinations: MapDestination[];
  savedIds: string[];
  visitedIds: string[];
  onClose: () => void;
  onToggleVisited: (spotId: string) => void;
  onRemoveSaved: (spotId: string) => void;
  onClearAllSaved: () => void;
  onJumpToSpot: (destinationId: string, editionId: string, spotId: string) => void;
}

export function ItineraryDrawer({
  isOpen,
  destinations,
  savedIds,
  visitedIds,
  onClose,
  onToggleVisited,
  onRemoveSaved,
  onClearAllSaved,
  onJumpToSpot,
}: ItineraryDrawerProps) {
  const [copied, setCopied] = useState(false);

  if (!isOpen) return null;

  const entries = collectSavedEntries(destinations, savedIds, visitedIds);
  const visitedCount = entries.filter((e) => e.isVisited).length;

  const grouped = new Map<string, typeof entries>();
  for (const entry of entries) {
    const list = grouped.get(entry.destination.id) ?? [];
    list.push(entry);
    grouped.set(entry.destination.id, list);
  }

  const handleCopyText = async () => {
    const text = formatItineraryText(destinations, savedIds, visitedIds);
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      // Fallback textarea copy if clipboard API unavailable
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end"
      role="dialog"
      aria-modal="true"
      aria-labelledby="itinerary-drawer-title"
    >
      {/* Backdrop */}
      <div
        className="fixed inset-0 bg-[#1C1917]/45 backdrop-blur-[1px]"
        onClick={onClose}
        aria-hidden="true"
      />

      {/* Drawer Panel */}
      <div className="relative z-10 w-full max-w-md bg-[#FBF9F5] h-full shadow-2xl border-l border-stone-300 flex flex-col">
        <div className="px-6 py-4 border-b border-stone-200 flex items-center justify-between gap-4 bg-[#F6F3EC]">
          <div>
            <h2
              id="itinerary-drawer-title"
              className="font-editorial text-xl font-bold text-[#1C1917]"
            >
              我的贵州逛吃清单
            </h2>
            <p className="text-xs text-stone-500 mt-0.5 tabular-nums">
              已收藏 {entries.length} 处 · 已打卡 {visitedCount} 处
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭逛吃清单"
            className="p-2 rounded-md text-stone-600 hover:text-stone-950 hover:bg-stone-200/70 transition-colors cursor-pointer"
          >
            <X className="w-5 h-5" aria-hidden="true" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto atlas-scroll px-6 py-5">
          {entries.length === 0 ? (
            <div className="py-16 text-center">
              <p className="font-editorial text-lg text-stone-700">清单还是空的</p>
              <p className="text-xs text-stone-500 mt-2 leading-relaxed max-w-xs mx-auto">
                在手绘地图中点击任意景点、美食老店或本地风味插画，在详情页点击「加入逛吃清单」，即可整理专属行程。
              </p>
              <button
                type="button"
                onClick={onClose}
                className="mt-5 px-4 py-2 text-xs font-medium bg-[#193B2D] text-[#FBF9F5] rounded-md hover:bg-[#132E23] cursor-pointer"
              >
                去地图探索
              </button>
            </div>
          ) : (
            <div className="space-y-6">
              {Array.from(grouped.values()).map((cityItems) => {
                const dest = cityItems[0].destination;
                return (
                  <section key={dest.id}>
                    <div className="flex items-baseline justify-between pb-2 border-b border-stone-200">
                      <h3 className="font-editorial text-sm font-bold text-[#193B2D]">
                        {dest.region} · {dest.title.replace(/逛吃地?图$/, '')}
                      </h3>
                      <span className="text-[11px] text-stone-500 tabular-nums">
                        {cityItems.length} 处
                      </span>
                    </div>

                    <ul className="divide-y divide-stone-200/70">
                      {cityItems.map((item) => (
                        <li
                          key={item.spot.id}
                          className="py-3 flex items-start justify-between gap-3"
                        >
                          <div className="min-w-0 flex-1">
                            <button
                              type="button"
                              onClick={() => {
                                onJumpToSpot(dest.id, item.editionId, item.spot.id);
                                onClose();
                              }}
                              className="text-left group cursor-pointer"
                            >
                              <div className="flex items-center gap-1.5">
                                <span
                                  className={`text-sm font-medium group-hover:text-[#193B2D] transition-colors ${
                                    item.isVisited
                                      ? 'line-through text-stone-400'
                                      : 'text-[#1C1917]'
                                  }`}
                                >
                                  {item.spot.name}
                                </span>
                                <MapPin
                                  className="w-3 h-3 text-stone-400 group-hover:text-[#193B2D] shrink-0"
                                  aria-hidden="true"
                                />
                              </div>
                              <div className="text-[11px] text-stone-500 mt-0.5 tabular-nums">
                                {CATEGORY_LABELS[item.spot.category]} · {item.spot.priceOrTicket}
                              </div>
                            </button>
                          </div>

                          <div className="flex items-center gap-1 shrink-0">
                            <button
                              type="button"
                              onClick={() => onToggleVisited(item.spot.id)}
                              aria-label={
                                item.isVisited
                                  ? `取消${item.spot.name}的已打卡状态`
                                  : `标记${item.spot.name}为已打卡`
                              }
                              aria-pressed={item.isVisited}
                              className={`p-1.5 rounded transition-colors cursor-pointer ${
                                item.isVisited
                                  ? 'text-[#193B2D] bg-[#EFEAE0]'
                                  : 'text-stone-400 hover:text-stone-700 hover:bg-stone-100'
                              }`}
                            >
                              <CheckCircle2 className="w-4 h-4" aria-hidden="true" />
                            </button>
                            <button
                              type="button"
                              onClick={() => onRemoveSaved(item.spot.id)}
                              aria-label={`从清单移出${item.spot.name}`}
                              className="p-1.5 rounded text-stone-400 hover:text-[#B8421B] hover:bg-stone-100 transition-colors cursor-pointer"
                            >
                              <Trash2 className="w-4 h-4" aria-hidden="true" />
                            </button>
                          </div>
                        </li>
                      ))}
                    </ul>
                  </section>
                );
              })}
            </div>
          )}
        </div>

        {/* Footer Actions */}
        {entries.length > 0 && (
          <div className="px-6 py-4 border-t border-stone-200 bg-[#F6F3EC] flex items-center justify-between gap-3">
            <button
              type="button"
              onClick={handleCopyText}
              className="flex-1 inline-flex items-center justify-center gap-2 px-4 py-2.5 text-xs sm:text-sm font-medium bg-[#193B2D] text-[#FBF9F5] hover:bg-[#132E23] rounded-md transition-colors cursor-pointer"
            >
              {copied ? (
                <Check className="w-4 h-4" aria-hidden="true" />
              ) : (
                <Copy className="w-4 h-4" aria-hidden="true" />
              )}
              <span>{copied ? '已复制行程文本' : '复制行程文本'}</span>
            </button>
            <button
              type="button"
              onClick={onClearAllSaved}
              className="px-3.5 py-2.5 text-xs font-medium text-stone-600 hover:text-[#B8421B] border border-stone-300 rounded-md hover:bg-stone-100 transition-colors cursor-pointer"
            >
              清空
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
