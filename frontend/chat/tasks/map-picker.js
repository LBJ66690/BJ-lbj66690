import { choice, differentPlaces } from "./fields.js";

export default {
  title: "地图与路线",
  taskType: "map_route",
  note: "选择已收录的地点，再查询驾车或步行路线。",
  fields: [
    {name: "origin", label: "起点", type: "catalog"},
    {name: "destination", label: "终点", type: "catalog"},
    choice("mode", "出行方式", [{value: "car", label: "驾车"}, {value: "walk", label: "步行"}]),
  ],
  validate(values) {
    for (const side of ["origin", "destination"]) {
      if (values[side]?.startsWith("amap:")) return [side, "当前路线查询仅支持目录地点。"];
    }
    return differentPlaces(values);
  },
  parameters: q => q,
  prompt: (q, label) => `查询从${label("origin")}到${label("destination")}的${label("mode")}路线。`,
};
