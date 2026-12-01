import { date, count } from "./fields.js";

export default {
  title: "酒店搜索",
  taskType: "hotel_search",
  fields: [
    {name: "place_id", label: "入住区域", type: "area"}, date("check_in", "入住日期"),
    count("nights", "入住晚数", 1, 14, 1), count("adults", "成人数量", 1, 9, 2),
    count("children", "儿童数量", 0, 3, 0),
    {name: "child_ages", label: "儿童周岁（有儿童时必填）", placeholder: "如 3、7", type: "text", optional: true},
    count("rooms", "房间数量", 1, 3, 1), {name: "next_stop_id", label: "下一站（选填）", type: "catalog", optional: true},
  ],
  validate(q) {
    const ages = q.child_ages ? q.child_ages.split(/[、,，\s]+/) : [];
    if (ages.length !== q.children || ages.some(age => !/^\d{1,2}$/.test(age) || Number(age) > 17)) {
      return ["child_ages", "请为每位儿童填写一个 0 至 17 周岁的年龄；没有儿童时请留空。"];
    }
    return null;
  },
  parameters(q) {
    const {child_ages, next_stop_id, ...rest} = q;
    return {...rest, child_ages: child_ages ? child_ages.split(/[、,，\s]+/).map(Number) : [],
      ...(next_stop_id ? {next_stop_id} : {})};
  },
  prompt: (q, label) => `查询${label("place_id")}的酒店，${q.check_in} 入住 ${q.nights} 晚，${q.adults} 位成人、${q.children} 位儿童，${q.rooms} 间房。`,
};
