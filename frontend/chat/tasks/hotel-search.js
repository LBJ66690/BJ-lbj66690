import { place, date, count } from "./fields.js";

export default {
  title: "酒店搜索",
  fields: [
    place("destination", "入住区域", "如贵阳甲秀楼附近"), date("checkIn", "入住日期"),
    date("checkOut", "离店日期"), count("rooms", "房间数", 1, 6, 1),
    count("adults", "成人数", 1, 9, 2), { name: "childAges", label: "儿童年龄（选填）", placeholder: "如 3、7", type: "text", optional: true },
  ],
  validate(q) {
    if (q.checkOut <= q.checkIn) return ["checkOut", "离店日期须晚于入住日期。"];
    if (q.childAges && !/^\d{1,2}(?:[、,，\s]+\d{1,2})*$/.test(q.childAges)) return ["childAges", "请填写儿童的周岁年龄，用顿号分隔。"];
    if (q.childAges && q.childAges.split(/[、,，\s]+/).some(age => Number(age) > 17)) return ["childAges", "请填写 0 至 17 周岁。"];
    return null;
  },
  prompt: q => `请查${q.destination}的酒店，${q.checkIn} 入住，${q.checkOut} 离店，${q.rooms} 间房、${q.adults} 位成人${q.childAges ? "，儿童年龄 " + q.childAges + " 岁" : "，无儿童"}。`,
  sample: { title: "贵阳南明河畔 · 双床房", details: ["1 间房 · 2 位成人", "正式查询时将核对入住日期、房型与每晚参考价。"] },
};
