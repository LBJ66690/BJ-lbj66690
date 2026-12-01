import { place, choice, differentPlaces } from "./fields.js";

export default {
  title: "地图与路线",
  fields: [
    place("origin", "起点", "如贵阳北站"), place("destination", "终点", "如甲秀楼"),
    choice("mode", "出行方式", ["驾车", "步行", "公共交通"]),
  ],
  validate: differentPlaces,
  prompt: q => `请帮我查从${q.origin}到${q.destination}的${q.mode}路线，说明距离、预计用时和途中注意事项。`,
  sample: { title: "贵阳市区 · 路线示意", stops: ["贵阳北站", "甲秀楼"], details: ["驾车 · 距离和耗时待实际查询"] },
};
