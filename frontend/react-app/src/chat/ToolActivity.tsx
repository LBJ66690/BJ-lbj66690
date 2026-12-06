import { useState } from "react";
import type { RunView } from "../state/runReducer";

const TOOL_LABELS: Readonly<Record<string, string>> = {
  discover_capabilities: "查看可用能力",
  search_guizhou_knowledge: "检索本地知识库",
  weather_forecast: "查询天气",
  route: "查询地图路线",
  route_matrix: "查询路线距离",
  search_places: "查找地图地点",
  resolve_guizhou_place: "核对贵州地点",
  map_route: "查询地图路线",
  read_skill: "阅读旅行规程",
  search_travel_sources: "补查网络资料",
  web_search: "补查网络资料",
  web_fetch: "读取网页原文",
  verify_travel_notice: "核验公告",
  read_observation: "读取查询回执",
  search_trains: "查询铁路车次",
  rail_search: "查询铁路车次",
  "get-tickets": "查询铁路车次",
  "get-station-code-by-names": "核对铁路车站",
  flight_search: "查询航班",
  hotel_search: "查询酒店",
  search_flights: "查询航班",
  search_hotels: "查询酒店",
  preview_itinerary_draft: "校验行程草案",
  preview_saved_trip_edit: "预览行程修改",
};

const TOOL_STATUS: Readonly<Record<string, string>> = {
  running: "进行中", pass: "已完成", ok: "已完成", completed: "已完成",
  partial: "部分成功", no_evidence: "无有效资料", no_results: "无有效资料",
  needs_input: "待补充条件", timeout: "已超时", unavailable: "暂不可用",
  fail: "失败", failed: "失败", error: "失败",
  cancelled: "已取消", interrupted: "已中断", skipped: "未执行", reused: "已复用",
  returned: "已返回，待核对",
};

type ToolRow = {
  id: string;
  name: string;
  status: string;
  elapsed?: number;
  reused?: boolean;
};

export function ToolActivity({
  tools = [], activity = [], completed, state,
}: {
  tools?: RunView["tools"];
  activity?: RunView["activity"];
  completed?: NonNullable<RunView["result"]>["tool_activity"];
  state?: RunView["state"];
}) {
  const [userOpen, setUserOpen] = useState<boolean | null>(null);
  const open = userOpen ?? state === "running";
  const rows = new Map<string, ToolRow>();
  for (const item of tools) {
    const status = item.status ?? (item.phase === "started"
      ? state === "running" ? "running" : state === "cancelled" || state === "interrupted" ? state : "unknown"
      : "unknown");
    rows.set(item.id, { id: item.id, name: item.name, status,
      elapsed: item.elapsed_ms, reused: item.cache_reused });
  }
  for (const item of completed ?? []) {
    rows.set(item.call_id, { id: item.call_id, name: item.name, status: item.status,
      elapsed: item.elapsed_ms, reused: item.cache_reused });
  }
  const count = rows.size + activity.length;
  if (!count) return null;
  return <details className="react-chat__activity" open={open}>
    <summary onClick={event => {
      event.preventDefault();
      setUserOpen(!open);
    }}>工具进度（{count}）</summary>
    <ul aria-label={activity.length ? "本次运行活动" : "实际工具调用"}>
      {activity.map(({ seq, label }) => <li key={seq}>{label}</li>)}
      {Array.from(rows.values(), tool => <li key={tool.id} data-tool-call-id={tool.id}>
        <span>{TOOL_LABELS[tool.name] ?? "执行旅行工具"}</span>
        <span>{TOOL_STATUS[tool.status.toLowerCase()] ?? "状态待查"}</span>
        {Number.isFinite(tool.elapsed) && (tool.elapsed ?? 0) >= 0 && <span>{tool.elapsed} ms</span>}
        {tool.reused && tool.status.toLowerCase() !== "reused" && <span>已复用</span>}
      </li>)}
    </ul>
  </details>;
}
