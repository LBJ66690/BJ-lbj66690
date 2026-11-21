import test from 'node:test';
import assert from 'node:assert/strict';
import {
  clampPan,
  clampZoom,
  collectSavedEntries,
  computeFocusPan,
  countByCategory,
  filterSpots,
  formatItineraryText,
  getAdjacentSpot,
  getCityProgress,
  toggleIdInList,
} from './atlas';
import type { MapDestination, MapHotspot } from '../types/atlas';

const sampleSpots: MapHotspot[] = [
  {
    id: 'spot-1',
    name: '王记牛肉粉',
    subtitle: '花溪老牌原汤牛肉粉',
    category: 'shop',
    x: 75,
    y: 44.5,
    description: '本地人常吃的清炖原汤牛肉粉，酸莲花白免费自取。',
    highlights: ['原汤牛肉粉', '酸泡菜'],
    priceOrTicket: '人均 ¥15',
    bestTime: '07:30–14:00',
    locationHint: '民主路水岸花街东段',
    insiderTip: '加一勺煳辣椒更香。',
  },
  {
    id: 'spot-2',
    name: '花溪公园',
    subtitle: '贵阳高原明珠园林',
    category: 'landmark',
    x: 12.8,
    y: 52.5,
    description: '依花溪河而建的山水公园，春赏樱花秋看红叶。',
    highlights: ['百步桥', '麟山亭'],
    priceOrTicket: '免费开放',
    bestTime: '全天',
    locationHint: '甲秀南路东侧',
    insiderTip: '清晨沿河散步最静谧。',
  },
  {
    id: 'spot-3',
    name: '安顺裹卷',
    subtitle: '薄米皮卷时蔬与辣椒酱',
    category: 'food',
    x: 85,
    y: 65.5,
    description: '晶莹米皮包裹海带丝、豆芽、绿豆面与特制辣椒酱。',
    highlights: ['鸡辣椒味', '青椒肉末味'],
    priceOrTicket: '约 ¥10 / 盒',
    bestTime: '全天',
    locationHint: '顾府街沿街老摊',
    insiderTip: '推荐拼多种辣度口味。',
  },
];

const sampleDestination: MapDestination = {
  id: 'guiyang-huaxi',
  region: '贵阳 · 花溪',
  cityName: '贵阳',
  title: '花溪十字街逛吃地图',
  tagline: '花溪河畔的一碗粉与慢街区',
  intro: '介绍文案',
  bestSeason: '四季皆宜',
  editions: [
    {
      id: 'huaxi-panoramic',
      label: '全景街区图',
      imageUrl: '/assets/example.png',
      aspectWidth: 1536,
      aspectHeight: 1024,
      scaleNote: '街区示意',
      spots: sampleSpots,
      route: {
        title: '半日逛吃线',
        duration: '2.5 小时',
        summary: '公园散步接粉馆',
        stopIds: ['spot-2', 'spot-1'],
      },
    },
  ],
};

test('clampZoom bounds zoom within [1, 2.4]', () => {
  assert.equal(clampZoom(0.5), 1);
  assert.equal(clampZoom(1.654), 1.65);
  assert.equal(clampZoom(5), 2.4);
  assert.equal(clampZoom(Number.NaN), 1);
});

test('computeFocusPan returns zero offset at 1x and clamped offset when zoomed', () => {
  assert.deepEqual(computeFocusPan(80, 20, 1), { tx: 0, ty: 0 });
  const zoomed = computeFocusPan(10, 90, 2);
  // At 2x zoom, maxOffset = (1 / 4) * 100 = 25%
  assert.deepEqual(zoomed, { tx: 25, ty: -25 });
  assert.deepEqual(clampPan(40, -40, 2), { tx: 25, ty: -25 });
});

test('filterSpots filters by category and search query across highlights', () => {
  assert.equal(filterSpots(sampleSpots, 'all', '').length, 3);
  assert.equal(filterSpots(sampleSpots, 'shop', '').length, 1);
  assert.equal(filterSpots(sampleSpots, 'all', '百步桥')[0]?.id, 'spot-2');
  assert.equal(filterSpots(sampleSpots, 'food', '米皮')[0]?.id, 'spot-3');
  assert.equal(filterSpots(sampleSpots, 'landmark', '牛肉粉').length, 0);
});

test('toggleIdInList adds and removes IDs immutably', () => {
  const added = toggleIdInList(['a'], 'b');
  assert.deepEqual(added, ['a', 'b']);
  const removed = toggleIdInList(added, 'a');
  assert.deepEqual(removed, ['b']);
});

test('getAdjacentSpot cycles forward and backward cleanly', () => {
  assert.equal(getAdjacentSpot(sampleSpots, 'spot-1', 'next')?.id, 'spot-2');
  assert.equal(getAdjacentSpot(sampleSpots, 'spot-3', 'next')?.id, 'spot-1');
  assert.equal(getAdjacentSpot(sampleSpots, 'spot-1', 'prev')?.id, 'spot-3');
  assert.equal(getAdjacentSpot([], 'spot-1', 'next'), null);
});

test('getCityProgress and countByCategory compute accurate counts', () => {
  assert.deepEqual(getCityProgress(sampleDestination, ['spot-1', 'spot-2']), {
    visited: 2,
    total: 3,
    percent: 67,
  });
  assert.deepEqual(countByCategory(sampleSpots), {
    all: 3,
    landmark: 1,
    shop: 1,
    food: 1,
    transit: 0,
  });
});

test('collectSavedEntries and formatItineraryText group saved spots clearly', () => {
  const entries = collectSavedEntries([sampleDestination], ['spot-1', 'spot-2'], ['spot-2']);
  assert.equal(entries.length, 2);
  assert.equal(entries[0].isVisited, false);
  assert.equal(entries[1].isVisited, true);

  const text = formatItineraryText([sampleDestination], ['spot-1', 'spot-2'], ['spot-2']);
  assert.match(text, /王记牛肉粉/);
  assert.match(text, /\[已打卡\] 花溪公园/);
  assert.match(text, /\[待探索\] 王记牛肉粉/);
});
