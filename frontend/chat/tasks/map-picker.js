import { choice, differentPlaces } from "./fields.js";

export default {
  title: "地图与路线",
  taskType: "map_route",
  note: "在地点目录内选择起终点。景区参考点与入口按目录标注，此处不支持地图点击选点。",
  fields: [
    {name: "origin", label: "起点", type: "catalog"},
    {name: "destination", label: "终点", type: "catalog"},
    choice("mode", "出行方式", [{value: "car", label: "驾车"}, {value: "walk", label: "步行"}]),
  ],
  validate: differentPlaces,
  parameters: q => q,
  prompt: (q, label) => `查询从${label("origin")}到${label("destination")}的${label("mode")}路线。`,
};
