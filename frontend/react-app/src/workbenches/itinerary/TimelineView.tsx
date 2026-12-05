import type { ReactNode } from "react";
import { safeLink } from "../../chat/chatBehavior";
import {
  activityLabel, amount, dateTime, feasibilityLabel, minutes, time,
  type Block, type Day, type Evidence, type Proposal, type Stop, type Timeline,
} from "./model";

const modes: Record<string, string> = {
  walk: "步行", shuttle: "接驳车", bus: "公交", car: "驾车", taxi: "出租车", rail: "铁路",
  flight: "航班", metro: "地铁",
};
const categories: Record<string, string> = {
  hotel: "住宿", meal: "餐饮", transport: "交通", ticket: "门票", shuttle: "接驳", other: "其他",
};
const sourceTypes: Record<string, string> = {
  fixture: "离线资料", official: "官方原文", operator: "运营方", provider: "供应商", user: "用户提供",
  local_knowledge: "本地知识库", traveler_experience: "游客经验", web_search: "网络搜索线索",
};

const statusText = (status?: string) => ({
  known: "已知", verified: "已核实", confirmed: "已确认", estimate: "估算", suggested: "建议",
  conflict: "有冲突", conflicted: "来源冲突", contradicted: "来源冲突", pass: "通过",
  fail: "有冲突", unknown: "待核实", unconfirmed: "待核实", needs_verification: "待核实",
}[status ?? ""] ?? "待核实");

function LegLine({ leg }: { leg?: Stop["incoming_leg"] }) {
  if (!leg) return null;
  const route = [leg.from_label, leg.to_label].filter(Boolean).join(" → ");
  const live = leg.data_mode === "live" && Number.isFinite(leg.distance_m) && Number.isFinite(leg.duration_s);
  return <p className="itinerary-detail">转移{route && " · " + route}
    {leg.mode && modes[leg.mode] && " · " + modes[leg.mode]} · {minutes(leg.travel_min)} · {statusText(leg.status)}
    {live && ` · 路线查询 ${leg.distance_m} 米 / ${leg.duration_s} 秒`}</p>;
}

function Flags({ item, locked }: { item: Stop | Block; locked?: boolean }) {
  return <>{(locked || item.locked) && <span className="itinerary-flag">已锁定</span>}
    {item.completed && <span className="itinerary-flag">已完成</span>}
    {item.required && <span className="itinerary-flag">必去 · 已确认</span>}</>;
}

export function DayTimeline({ day, last, timeline, lockedIds, actions }: {
  day: Day; last: boolean; timeline: Timeline; lockedIds: Set<string>;
  actions: (item?: Stop | Block) => ReactNode;
}) {
  const entries = [
    ...(day.stops ?? []).map(stop => ({ start: stop.arrival_local || stop.suggested_start_local, stop })),
    ...(day.time_blocks ?? []).map(block => ({ start: block.starts_at, block })),
  ].sort((a, b) => (a.start || "9999").localeCompare(b.start || "9999"));
  const access = day.travel_between_days;
  const locks = (timeline.locked_items ?? []).filter(lock => lock.departure_at?.slice(0, 10) === day.date);
  const hasReturn = (last && timeline.return_leg) || locks.length > 0;
  return <>
    {day.window && <p className="itinerary-detail">当日安排 · {time(day.window.starts_at)}–{time(day.window.ends_at)}</p>}
    {access && <div className="itinerary-activity">
      <h4>跨城转移 · {access.from_area} → {access.to_area}</h4>
      <p className="itinerary-detail">{access.earliest_arrival ? `预计 ${time(access.earliest_arrival)} 到达` : "到达时间待核实"}
        {" · "}{statusText(access.status)}</p>
      {access.segments?.map((leg, index) => <LegLine key={index} leg={{ ...leg, travel_min: leg.minutes }} />)}
    </div>}
    {entries.length ? <ol className="itinerary-timeline">
      {entries.map(entry => {
        if ("stop" in entry) {
          const { stop } = entry;
          const start = time(entry.start);
          const end = time(stop.departure_local || stop.suggested_end_local);
          return <li key={stop.stop_id} className="itinerary-activity">
            <h4>{stop.label || "行程站点"} <Flags item={stop} locked={lockedIds.has(stop.stop_id)} /></h4>
            <p>{start && end ? `${stop.arrival_local ? "安排" : "建议"} ${start}–${end}` : "到离时间待核实"}
              {stop.plan_role === "backup" ? " · 备选站" : ""}</p>
            <LegLine leg={stop.incoming_leg} />
            <p className="itinerary-detail">开放与预约 · {statusText(stop.opening?.status)}
              {stop.cost && ` · 本站费用 ${amount(stop.cost.total_fen, stop.cost.currency)}`}</p>
            {stop.opening?.reason && <p className="itinerary-detail">{stop.opening.reason}</p>}
            {stop.entrance_id?.startsWith("unverified-") && <p className="itinerary-detail">入口待核实</p>}
            {actions(stop)}
          </li>;
        }
        const { block } = entry;
        const place = activityLabel(timeline, block.location_ref);
        return <li key={block.block_id} className="itinerary-activity">
          <h4>{block.kind === "rest" ? "休息" : "用餐"} <Flags item={block} locked={lockedIds.has(block.block_id)} /></h4>
          <p>建议 {time(block.starts_at)}–{time(block.ends_at)} · {place ?? "地点待核实"}</p>
          <LegLine leg={block.incoming_leg} />
          {actions(block)}
        </li>;
      })}
    </ol> : <p>当天留白。</p>}
    {day.local_transfers?.map((leg, index) => <div className="itinerary-activity" key={index}>
      <h4>{time(leg.depart_at)} 建议出发 · {leg.from_label} → {leg.to_label}</h4>
      <p className="itinerary-detail">{leg.bus && `公交 ${leg.bus.line ?? ""} · 估算 ${minutes(leg.bus.minutes)}`}
        {leg.bus && leg.taxi && "；"}
        {leg.taxi && `打车 · 估算 ${minutes(leg.taxi.minutes)} · 整车参考 ${amount(leg.taxi.price_fen)}`}
        {!leg.bus && !leg.taxi && "路线及费用待核实"}</p>
    </div>)}
    {day.park_guidance?.ticket_channel && <p className="itinerary-detail">
      预约 · {day.park_guidance.ticket_channel} · {statusText(day.park_guidance.status)}</p>}
    {day.meal && <p className="itinerary-detail">用餐 · {day.meal.label} · {statusText(day.meal.opening_status)}</p>}
    {day.lodging_plan && <div className="itinerary-activity"><h4>住宿</h4>
      <p>{day.lodging_plan.same_as_previous ? "与前一晚连住" : "建议住宿"} · {day.lodging_plan.area_hint ?? "区域待确认"} · 未预订</p>
    </div>}
    {day.lodging && <p className="itinerary-detail">住宿 · {day.lodging.label}
      {day.lodging.check_in && ` · 入住 ${day.lodging.check_in}`}
      {day.lodging.nights && ` · ${day.lodging.nights} 晚`}</p>}
    {hasReturn && <div className="itinerary-activity"><h4>返程</h4>
      {locks.map(lock => <p key={lock.lock_id ?? lock.stable_id ?? lock.departure_at}>已锁定 · {lock.train_number} {dateTime(lock.departure_at)}</p>)}
      {last && timeline.return_leg && <><LegLine leg={timeline.return_leg} />
        <p>预计到站 · {time(timeline.return_leg.arrival_at) || "待核实"} · 进站缓冲 {minutes(timeline.return_leg.buffer_min)}</p>
      </>}
    </div>}
    {actions()}
  </>;
}

export function Sources({ items }: { items: Evidence[] }) {
  if (!items.length) return null;
  return <details className="itinerary-section">
    <summary>行程参考来源</summary>
    <ul>{items.map((row, index) => {
      const link = safeLink(row.source_url ?? row.url ?? "");
      const label = row.title ?? row.publisher ?? "参考资料";
      const scope = row.source_scope ?? row.source_kind ?? row.evidence_type ?? "";
      const applies = row.applies_to?.join("、") ?? row.target_date;
      const checked = row.collected_at ?? row.checked_at;
      return <li key={row.evidence_id ?? index}>
        {link ? <a href={link} target="_blank" rel="noopener noreferrer">{label}</a> : label}
        {sourceTypes[scope] && " · " + sourceTypes[scope]}{applies && " · 适用 " + applies}
        {checked && " · 核查 " + dateTime(checked)}{row.status && " · " + statusText(row.status)}
      </li>;
    })}</ul>
  </details>;
}

export function Details({ timeline, evidence }: { timeline: Timeline; evidence: Evidence[] }) {
  const { budget, party } = timeline;
  const map = (timeline.map_points ?? []).filter(point => Number.isFinite(point.latitude) && Number.isFinite(point.longitude));
  return <>
    <details open className="itinerary-section">
      <summary>费用与核验</summary>
      {party && <p>{[
        party.adults ? `${party.adults} 位成人` : "",
        party.children ? `${party.children} 位儿童` : "",
        !party.adults && party.travelers_total ? `${party.travelers_total} 位同行者` : "",
      ].filter(Boolean).join(" · ")}</p>}
      <dl className="itinerary-facts">
        <dt>当前状态</dt><dd>{feasibilityLabel(timeline.feasibility)}</dd>
        <dt>全团预算</dt><dd>{amount(budget?.cap_fen, budget?.currency)}</dd>
        {Boolean(budget?.known_lower_fen || budget?.items?.some(item => typeof item.subtotal_fen === "number")) &&
          <><dt>已知费用</dt><dd>{amount(budget?.known_lower_fen, budget?.currency)}</dd></>}
        <dt>费用合计</dt><dd>{amount(budget?.total_fen, budget?.currency)}</dd>
      </dl>
      {budget?.items?.length ? <ul>{budget.items.map((item, index) => <li key={item.item_id ?? index}>
        {categories[item.category] ?? "费用项目"} · {amount(item.subtotal_fen, budget.currency)}
        {item.missing_reason && " · " + item.missing_reason}
      </li>)}</ul> : null}
      {Boolean(timeline.pending?.length) && <><h4>待核实事项</h4>
        <ul>{timeline.pending?.map((line, index) => <li key={index}>{line}</li>)}</ul></>}
      {Boolean(timeline.validation_report?.rule_results?.length) && <details>
        <summary>校验明细</summary><ul>{timeline.validation_report?.rule_results?.filter(rule => rule.message)
          .map((rule, index) => <li key={index}>{statusText(rule.status)} · {rule.message}</li>)}</ul>
      </details>}
    </details>
    {map.length > 0 && <details className="itinerary-section"><summary>站点地图</summary>
      <ul>{map.map(point => <li key={point.id}>{point.label} · {point.latitude?.toFixed(5)}, {point.longitude?.toFixed(5)}
        {" · "}<a target="_blank" rel="noopener noreferrer"
          href={`https://www.openstreetmap.org/?mlat=${point.latitude}&mlon=${point.longitude}#map=17/${point.latitude}/${point.longitude}`}>地图</a>
      </li>)}</ul>
    </details>}
    <Sources items={evidence} />
  </>;
}

export function PatchDiff({ proposal, timeline }: { proposal: Proposal; timeline: Timeline }) {
  const changed = proposal.changes ?? [];
  const timeImpact = proposal.time_impact;
  const cost = proposal.cost_impact;
  return <>
    <h3>局部修改预览 · 原版本 r{proposal.base_revision}</h3>
    <p>范围 · {proposal.scope?.dates?.join("、") || "待核实"} · {feasibilityLabel(proposal.rule_status)}</p>
    {changed.length > 0 && <ul>{changed.map((change, index) => <li key={index}>{change.before} → {change.after}</li>)}</ul>}
    {Boolean(proposal.unchanged?.length) && <p>保留安排 · {proposal.unchanged?.map(id => activityLabel(timeline, id) ?? "原有安排").join("、")}</p>}
    {timeImpact && <p>时间变化 · {minutes(timeImpact.delta_min)} · 返程缓冲 {minutes(timeImpact.return_buffer_min)}</p>}
    {cost && <p>费用变化 · {amount(cost.delta_fen ?? cost.known_delta_fen, cost.currency)} · 总价 {amount(cost.after_total_fen, cost.currency)}</p>}
    {proposal.route_changes?.map((leg, index) => <p key={index}>受影响路段 ·
      {" "}{activityLabel(timeline, leg.stop_id) ?? "转移"} · {minutes(leg.before_min)} → {minutes(leg.after_min)}</p>)}
    {proposal.next_stop_impact?.filter(item => item.before !== item.after).map(item => <p key={item.date}>
      {item.date} 下一站 · {activityLabel(timeline, item.before) ?? "待核实"} → {activityLabel(timeline, item.after) ?? "待核实"}
    </p>)}
    {Boolean(proposal.pending?.length) && <ul className="itinerary-detail">{proposal.pending?.map((line, index) =>
      <li key={index}>待核实 · {line}</li>)}</ul>}
  </>;
}
