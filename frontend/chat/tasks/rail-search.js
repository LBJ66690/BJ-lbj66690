import { place, date, count, choice, differentPlaces } from "./fields.js";

export default {
  title: "火车票查询",
  fields: [
    place("origin", "出发地", "如上海虹桥"), place("destination", "到达地", "如贵阳北"),
    date("departureDate", "出发日期"), count("travelers", "成人乘客", 1, 9, 1),
    choice("seat", "席别", ["不限", "二等座", "一等座", "商务座", "卧铺"]),
  ],
  validate: differentPlaces,
  prompt: q => `请查 ${q.departureDate} 从${q.origin}到${q.destination}的火车票，${q.travelers} 位成人，席别${q.seat}。`,
  sample: { title: "贵阳北 → 安顺西", details: ["高铁 · 二等座", "车次、发车时间和余票将在实际查询时确认。"] },
};
