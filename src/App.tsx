import { useEffect, useMemo, useState } from 'react';
import { GUIZHOU_MAPS } from './data/guizhouMaps';
import type { AppView, MapHotspot, SpotCategory } from './types/atlas';
import {
  computeFocusPan,
  filterSpots,
  getAdjacentSpot,
  toggleIdInList,
} from './utils/atlas';
import { TopBar } from './components/TopBar';
import { DestinationBar } from './components/DestinationBar';
import { InteractiveMapCanvas } from './components/InteractiveMapCanvas';
import { DetailInspector } from './components/DetailInspector';
import { FoodCatalogView } from './components/FoodCatalogView';
import { CityGalleryView } from './components/CityGalleryView';
import { ItineraryDrawer } from './components/ItineraryDrawer';

const SAVED_STORAGE_KEY = 'guizhou_atlas_saved_v1';
const VISITED_STORAGE_KEY = 'guizhou_atlas_visited_v1';

function readStoredList(key: string): string[] {
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === 'string') : [];
  } catch {
    return [];
  }
}

export default function App() {
  const [activeView, setActiveView] = useState<AppView>('map');
  const [activeDestinationId, setActiveDestinationId] = useState<string>(GUIZHOU_MAPS[0].id);
  const [activeEditionId, setActiveEditionId] = useState<string>(GUIZHOU_MAPS[0].editions[0].id);
  const [selectedSpotId, setSelectedSpotId] = useState<string | null>(null);
  const [activeCategory, setActiveCategory] = useState<SpotCategory | 'all'>('all');
  const [searchQuery, setSearchQuery] = useState('');
  const [showPins, setShowPins] = useState(true);
  const [showRoute, setShowRoute] = useState(false);
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState<{ tx: number; ty: number }>({ tx: 0, ty: 0 });
  const [itineraryOpen, setItineraryOpen] = useState(false);

  const [savedIds, setSavedIds] = useState<string[]>(() => readStoredList(SAVED_STORAGE_KEY));
  const [visitedIds, setVisitedIds] = useState<string[]>(() => readStoredList(VISITED_STORAGE_KEY));

  useEffect(() => {
    try {
      window.localStorage.setItem(SAVED_STORAGE_KEY, JSON.stringify(savedIds));
    } catch {
      // Ignore storage quota errors
    }
  }, [savedIds]);

  useEffect(() => {
    try {
      window.localStorage.setItem(VISITED_STORAGE_KEY, JSON.stringify(visitedIds));
    } catch {
      // Ignore storage quota errors
    }
  }, [visitedIds]);

  const activeDestination = useMemo(
    () => GUIZHOU_MAPS.find((d) => d.id === activeDestinationId) ?? GUIZHOU_MAPS[0],
    [activeDestinationId],
  );

  const activeEdition = useMemo(
    () =>
      activeDestination.editions.find((e) => e.id === activeEditionId) ??
      activeDestination.editions[0],
    [activeDestination, activeEditionId],
  );

  const visibleSpots = useMemo(
    () => filterSpots(activeEdition.spots, activeCategory, searchQuery),
    [activeEdition.spots, activeCategory, searchQuery],
  );

  const selectedSpot = useMemo(
    () => activeEdition.spots.find((s) => s.id === selectedSpotId) ?? null,
    [activeEdition.spots, selectedSpotId],
  );

  const handleSelectDestination = (destId: string, editionId?: string, spotId?: string | null) => {
    const dest = GUIZHOU_MAPS.find((d) => d.id === destId) ?? GUIZHOU_MAPS[0];
    const nextEd =
      (editionId ? dest.editions.find((e) => e.id === editionId) : undefined) ?? dest.editions[0];
    setActiveDestinationId(dest.id);
    setActiveEditionId(nextEd.id);
    setSelectedSpotId(spotId ?? null);
    setActiveCategory('all');
    setSearchQuery('');
    setShowRoute(false);
    setZoom(1);
    setPan({ tx: 0, ty: 0 });
    setActiveView('map');
  };

  const handleChangeEdition = (editionId: string) => {
    setActiveEditionId(editionId);
    setSelectedSpotId(null);
    setActiveCategory('all');
    setSearchQuery('');
    setShowRoute(false);
    setZoom(1);
    setPan({ tx: 0, ty: 0 });
  };

  const handleSelectSpot = (spot: MapHotspot) => {
    setSelectedSpotId(spot.id);
    if (zoom > 1) {
      setPan(computeFocusPan(spot.x, spot.y, zoom));
    }
  };

  const handleFocusSpotOnMap = (spot: MapHotspot) => {
    const targetZoom = 1.75;
    setZoom(targetZoom);
    setPan(computeFocusPan(spot.x, spot.y, targetZoom));
  };

  const handleStepSpot = (direction: 'prev' | 'next') => {
    const list = visibleSpots.length > 0 ? visibleSpots : activeEdition.spots;
    const next = getAdjacentSpot(list, selectedSpotId, direction);
    if (next) {
      handleSelectSpot(next);
    }
  };

  // Keyboard navigation: Escape closes drawer or deselects spot; Left/Right steps spots
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA')) {
        return;
      }
      if (e.key === 'Escape') {
        if (itineraryOpen) {
          setItineraryOpen(false);
        } else if (selectedSpotId) {
          setSelectedSpotId(null);
        }
      } else if (activeView === 'map' && selectedSpotId && !itineraryOpen) {
        if (e.key === 'ArrowRight') {
          e.preventDefault();
          const list = visibleSpots.length > 0 ? visibleSpots : activeEdition.spots;
          const next = getAdjacentSpot(list, selectedSpotId, 'next');
          if (next) setSelectedSpotId(next.id);
        } else if (e.key === 'ArrowLeft') {
          e.preventDefault();
          const list = visibleSpots.length > 0 ? visibleSpots : activeEdition.spots;
          const prev = getAdjacentSpot(list, selectedSpotId, 'prev');
          if (prev) setSelectedSpotId(prev.id);
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [activeView, activeEdition.spots, itineraryOpen, selectedSpotId, visibleSpots]);

  return (
    <div className="min-h-screen flex flex-col bg-[#F6F3EC] text-[#1C1917]">
      <TopBar
        activeView={activeView}
        onChangeView={setActiveView}
        savedCount={savedIds.length}
        onOpenItinerary={() => setItineraryOpen(true)}
      />

      {activeView === 'map' && (
        <>
          <DestinationBar
            destinations={GUIZHOU_MAPS}
            activeId={activeDestination.id}
            onSelect={(id) => handleSelectDestination(id)}
            visitedIds={visitedIds}
          />

          <main className="flex-1 max-w-[1440px] w-full mx-auto px-4 sm:px-6 lg:px-8 py-5 sm:py-6">
            <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_380px] xl:grid-cols-[minmax(0,1fr)_410px] gap-6 items-start">
              <InteractiveMapCanvas
                destination={activeDestination}
                edition={activeEdition}
                visibleSpots={visibleSpots}
                selectedSpotId={selectedSpotId}
                activeCategory={activeCategory}
                showPins={showPins}
                showRoute={showRoute}
                zoom={zoom}
                pan={pan}
                savedIds={savedIds}
                visitedIds={visitedIds}
                onSelectSpot={handleSelectSpot}
                onChangeCategory={(cat) => {
                  setActiveCategory(cat);
                  if (
                    cat !== 'all' &&
                    selectedSpot &&
                    selectedSpot.category !== cat
                  ) {
                    setSelectedSpotId(null);
                  }
                }}
                onChangeEdition={handleChangeEdition}
                onTogglePins={() => setShowPins((prev) => !prev)}
                onToggleRoute={() => setShowRoute((prev) => !prev)}
                onZoomChange={(nextZoom, nextPan) => {
                  setZoom(nextZoom);
                  if (nextPan) {
                    setPan(nextPan);
                  } else if (nextZoom <= 1) {
                    setPan({ tx: 0, ty: 0 });
                  }
                }}
                onResetView={() => {
                  setZoom(1);
                  setPan({ tx: 0, ty: 0 });
                }}
              />

              <DetailInspector
                destination={activeDestination}
                edition={activeEdition}
                visibleSpots={visibleSpots}
                selectedSpot={selectedSpot}
                searchQuery={searchQuery}
                showRoute={showRoute}
                savedIds={savedIds}
                visitedIds={visitedIds}
                onSearchChange={setSearchQuery}
                onClearFilters={() => {
                  setActiveCategory('all');
                  setSearchQuery('');
                }}
                onSelectSpot={handleSelectSpot}
                onCloseSpot={() => setSelectedSpotId(null)}
                onStepSpot={handleStepSpot}
                onFocusSpotOnMap={handleFocusSpotOnMap}
                onToggleSave={(id) => setSavedIds((prev) => toggleIdInList(prev, id))}
                onToggleVisited={(id) => setVisitedIds((prev) => toggleIdInList(prev, id))}
                onToggleRoute={() => setShowRoute((prev) => !prev)}
              />
            </div>
          </main>
        </>
      )}

      {activeView === 'foods' && (
        <FoodCatalogView
          savedIds={savedIds}
          onToggleSave={(id) => setSavedIds((prev) => toggleIdInList(prev, id))}
          onLocateOnMap={(destId, edId, spotId) => {
            handleSelectDestination(destId, edId, spotId);
          }}
        />
      )}

      {activeView === 'gallery' && (
        <CityGalleryView
          destinations={GUIZHOU_MAPS}
          visitedIds={visitedIds}
          onOpenDestination={(destId, edId) => handleSelectDestination(destId, edId)}
        />
      )}

      <footer className="mt-auto border-t border-stone-300/70 py-5 px-4 sm:px-6 lg:px-8">
        <div className="max-w-[1440px] mx-auto flex flex-wrap items-center justify-between gap-2 text-xs text-stone-500">
          <span>黔游手绘志 · 贵州九城逛吃互动地图</span>
          <span>支持键盘左右方向键切换点位 · 滚轮缩放与拖拽漫游</span>
        </div>
      </footer>

      <ItineraryDrawer
        isOpen={itineraryOpen}
        destinations={GUIZHOU_MAPS}
        savedIds={savedIds}
        visitedIds={visitedIds}
        onClose={() => setItineraryOpen(false)}
        onToggleVisited={(id) => setVisitedIds((prev) => toggleIdInList(prev, id))}
        onRemoveSaved={(id) => setSavedIds((prev) => prev.filter((item) => item !== id))}
        onClearAllSaved={() => setSavedIds([])}
        onJumpToSpot={(destId, edId, spotId) =>
          handleSelectDestination(destId, edId, spotId)
        }
      />
    </div>
  );
}
