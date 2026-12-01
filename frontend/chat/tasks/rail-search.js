import { date, count, differentPlaces } from "./fields.js";

export default {
  title: "火车票查询",
  taskType: "rail_search",
  note: "请从候选车站中选定出发站和到达站。人数用于解读报价，儿童票价以实际出票为准。",
  fields: [
    date("date", "出发日期"),
    {name: "origin_city", label: "出发城市", type: "city"},
    {name: "origin", label: "出发车站", type: "station", cityField: "origin_city"},
    {name: "destination_city", label: "到达城市", type: "city"},
    {name: "destination", label: "到达车站", type: "station", cityField: "destination_city"},
    count("adults", "成人数量", 1, 9, 1), count("children", "儿童数量", 0, 5, 0),
  ],
  validate: differentPlaces,
  parameters: q => q,
  prompt: (q, label) => `查询 ${q.date} ${label("origin")}到${label("destination")}的火车票，${q.adults} 位成人、${q.children} 位儿童。`,
};
