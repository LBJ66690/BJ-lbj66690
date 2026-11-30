---
id: S8
name: 地图周边与路段
version: 1.0.0
entrypoint: null
status: pending
binding_status: unbound
due_module: M19
allowed_capabilities: [map.geocode, map.poi_details, map.nearby, route.leg]
output_kinds: [map_candidates, route_leg]
---

# S8 地图周边与路段

## 用途与触发

用于地点与入口消歧、附近地点查询、地点详情和真实路线。用户问“到下一站多久”“附近有什么”“该选哪个入口”时触发。

## 不适用

不以直线距离代替通行路线，不把景区中心当入口，不混用坐标系，不凭地图收录推断实时营业或交通班次。

## 输入

输入必须符合 `skills/schemas/S8.input.json`。每次调用明确一种 `operation`；路线需可消歧起终点或点串，附近查询需锚点、类别和半径。OSM 使用 WGS84 纬度在前，高德使用 GCJ-02 经度在前。

## 执行契约

先解析和消歧地点，保留地点 ID 与坐标来源，再按实际工具 Schema 查询详情、附近点或路线。路线结果读取距离和时长；无路线、零候选和上游错误分别返回。额外地图工具必须在 M15B 真实发现后逐一授权，不能按手册名称猜测。

当前无完整生产入口，状态为 `pending/unbound`。`travel_transport_live.py`、`travel_transport_skills.py`、`travel_timeline_route.py` 可复用；地点详情、额外工具和模型选点仍待接。

## 输出

输出必须符合 `skills/schemas/S8.output.json`，包括操作类型、结果、候选、来源、采集时间、数据模式和证据 ID。缓存结果保留原采集时间，失败结果不得填入估算距离冒充真实路线。

## 缺项与失败

同名地点只要求用户做一个选择。缺起终点一端时只问该端；路线失败时保留地点候选并明确未获得可通行路线。

## 证据与测试映射

| 测试 ID | 目标 | 状态 |
| --- | --- | --- |
| 15-01 | 地点、周边、路线及坐标边界登记 | NOT_RUN |
| S8-M19-positive-1/2/3 | 三种自然表达完成地点或路线调用与消费 | NOT_RUN |
| S8-M19-boundary | 同名点、入口歧义、无路线与坐标系检查 | NOT_RUN |

现有适配代码不计为本 Skill 已完成；当前执行与验收均为 NOT_RUN。
