import { segment } from "../api/client";
import { record } from "../workbenches/navigation";

type Result = Readonly<Record<string, unknown>>;
const show = (value: unknown) => typeof value === "string" || typeof value === "number" ? String(value) : undefined;
const rowList = (value: unknown) => Array.isArray(value) ? value.flatMap(item => {
  const row = record(item);
  return row ? [row] : [];
}) : [];

export function ResultExtras({ result }: { result: Result }) {
  const itinerary = result.kind === "itinerary" ? result : record(result.itinerary_draft);
  const days = rowList(record(itinerary?.timeline)?.days);
  const report = result.kind === "recheck" ? record(result.report) : undefined;
  const checks = rowList(report?.station_changes);
  const changes = result.kind === "patch_preview" ? rowList(result.changes) : [];
  const exports = result.kind === "trip_exports" ? rowList(result.exports)
    : result.kind === "export_result" ? [result] : [];
  const points = rowList(record(result.map_search)?.places);
  return <>
    {days.length > 0 && <details className="react-chat__sources">
      <summary>草案安排（{days.length} 天）</summary>
      <ol>{days.map((day, index) => {
        const blocks = [
          ...rowList(day.stops).map(stop => ({ title: show(stop.label),
            start: show(stop.arrival_local ?? stop.suggested_start_local),
            end: show(stop.departure_local ?? stop.suggested_end_local) })),
          ...rowList(day.time_blocks).map(block => ({ title: block.kind === "rest" ? "休息" : block.kind === "meal" ? "用餐" : undefined,
            start: show(block.starts_at), end: show(block.ends_at) })),
        ].filter(block => block.title).sort((a, b) => (a.start ?? "9").localeCompare(b.start ?? "9"));
        const lodging = record(day.lodging_plan);
        return <li key={show(day.day_id) ?? index}>
          <strong>{show(day.date) ?? "第 " + (index + 1) + " 天"}</strong>
          {blocks.length > 0 && <ul>{blocks.map((block, position) => <li key={position}>
            {block.start && block.end ? block.start.slice(11, 16) + "–" + block.end.slice(11, 16) + " " : ""}{block.title}
          </li>)}</ul>}
          {lodging?.same_as_previous === true ? <span> · 连住</span>
            : typeof lodging?.area_hint === "string" && <span> · 住宿区域建议 {lodging.area_hint}</span>}
        </li>;
      })}</ol>
    </details>}
    {checks.length > 0 && <details className="react-chat__sources">
      <summary>行程核对结果（{checks.length} 项）</summary>
      <ul>{checks.map((item, index) => {
        const labels: Record<string, string> = {
          weather: "天气", opening: "开放", booking: "预约", last_service: "末班", quote: "价格",
        };
        const status: Record<string, string> = {
          unchanged: "未发现变化", changed: "有变化", pending: "待核实", conflict: "有冲突", verified: "已核实",
        };
        return <li key={index}>{[show(item.stop_label), labels[String(item.kind)], status[String(item.status)] ?? "待核实"]
          .filter(Boolean).join(" · ")}</li>;
      })}</ul>
    </details>}
    {changes.length > 0 && <ul className="react-chat__result">{changes.map((item, index) => <li key={index}>
      {[show(item.date), show(item.before), show(item.after)].filter(Boolean).join(" → ")}
    </li>)}</ul>}
    {points.length > 0 && <ul className="react-chat__result">{points.map((item, index) => <li key={show(item.id) ?? index}>
      {[show(item.label), show(item.address)].filter(Boolean).join(" · ")}
    </li>)}</ul>}
    {exports.map((item, index) => {
      const id = show(item.artifact_id);
      if (!id || !/^[0-9a-f]{32}$/.test(id)) return null;
      const href = "/api/v2/exports/" + segment(id);
      const format = show(item.actual_format ?? item.format)?.toUpperCase();
      const revision = show(item.revision);
      return <div key={id + index} className="compat-actions">
        {[format, revision && "r" + revision].filter(Boolean).join(" · ")}
        <a href={href} target="_blank" rel="noopener noreferrer">打开预览</a>
        <a href={href + "?download=1"} download>下载文件</a>
      </div>;
    })}
  </>;
}
