import { place, date, count, choice, differentPlaces } from "./fields.js";

export default {
  title: "航班查询",
  fields: [
    place("origin", "出发城市", "如上海"), place("destination", "到达城市", "如贵阳"),
    date("departureDate", "出发日期"), count("travelers", "成人乘客", 1, 9, 1),
    choice("cabin", "舱位", ["不限", "经济舱", "公务舱"]),
  ],
  validate: differentPlaces,
  prompt: q => `请查 ${q.departureDate} 从${q.origin}到${q.destination}的航班，${q.travelers} 位成人，舱位${q.cabin}。`,
  sample: { title: "上海浦东 → 贵阳龙洞堡", details: ["单程 · 经济舱", "实际航班、含税价格与行李额以查询时的报价为准。"] },
};
