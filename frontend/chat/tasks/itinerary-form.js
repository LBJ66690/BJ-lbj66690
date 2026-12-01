import { place, date, count, choice } from "./fields.js";

export default {
  title: "行程规划",
  fields: [
    place("destination", "目的地", "如贵阳、安顺"), date("startDate", "出发日期"),
    count("days", "旅行天数", 1, 7, 2), count("adults", "成人数", 1, 6, 2),
    choice("pace", "旅行节奏", ["常规节奏", "慢节奏"]),
    { name: "mustVisit", label: "想去的地方（选填）", type: "text", placeholder: "如青岩古镇", optional: true },
  ],
  prompt: q => `请规划${q.destination} ${q.days} 天的行程，${q.startDate} 出发，${q.adults} 位成人，${q.pace}${q.mustVisit ? "，想去" + q.mustVisit : ""}。`,
  sample: { title: "贵阳两日 · 城市漫步", details: ["第一天　甲秀楼与南明河畔", "第二天　青岩古镇"] },
};
