import { place, date, count, choice, differentPlaces } from "./fields.js";

export default {
  title: "航班查询",
  taskType: "flight_search",
  note: "支持中国大陆单程直飞查询。票价为单人基础参考价，税费及最终支付金额须另行确认。",
  fields: [
    place("origin", "出发城市或机场", "如上海或 PVG"), place("destination", "到达城市或机场", "如贵阳或 KWE"),
    date("depart_date", "出发日期"), count("adults", "成人数量", 1, 9, 1),
    choice("cabin", "舱位", [
      {value: "economy", label: "经济舱"}, {value: "premium_economy", label: "超级经济舱"},
      {value: "business", label: "公务舱"}, {value: "first", label: "头等舱"},
    ]),
    count("max_results", "最多返回航班数", 1, 12, 3),
    choice("nonstop", "航线类型", [{value: "true", label: "仅直飞"}]),
  ],
  validate: differentPlaces,
  parameters: q => ({...q, currency: "CNY", nonstop: true}),
  prompt: q => `查询 ${q.depart_date} ${q.origin}到${q.destination}的直飞航班，${q.adults} 位成人。`,
};
