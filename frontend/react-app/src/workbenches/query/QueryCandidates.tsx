import { useState } from "react";
import type { Run } from "../../api/types";
import { QUERY_PAGES, type QueryKind, type QueryTarget } from "./queryContract";

type Field = { label: string; value: string };
type Candidate = { id: string; title: string; fields: Field[] };
type Price = { value: number; currency: string; label: string };
export type QueryGroup = {
  id: string;
  cards: Candidate[];
  tripId?: string;
  tripRevision?: number;
  tripContextId: number;
  expiresAt: number;
  parameters: Readonly<Record<string, unknown>>;
};
type Sort = "provider" | "departure" | "duration" | "price";

function isObject(value: unknown): value is Readonly<Record<string, unknown>> {
  return Boolean(value && typeof value === "object" && !Array.isArray(value));
}

export function readQueryGroup(run: Run | null, kind: QueryKind, conversation: string): QueryGroup | null {
  const result = run?.result?.result;
  if (result?.kind !== "structured_task" || result.task_type !== QUERY_PAGES[kind].type ||
      result.conversation_id !== conversation || typeof result.query_id !== "string" || !Array.isArray(result.cards)) return null;
  const cards = result.cards.flatMap((row): Candidate[] => {
    if (!isObject(row) || typeof row.candidate_id !== "string" || typeof row.title !== "string" || !Array.isArray(row.fields)) return [];
    const fields = row.fields.flatMap((field): Field[] => isObject(field) && typeof field.label === "string" && typeof field.value === "string"
      ? [{ label: field.label, value: field.value }] : []);
    return [{ id: row.candidate_id, title: row.title, fields }];
  });
  const tripRef = result.trip_ref;
  const expiresAt = typeof result.expires_at === "string" ? Date.parse(result.expires_at) : NaN;
  return {
    id: result.query_id, cards,
    tripId: isObject(tripRef) && typeof tripRef.trip_id === "string" ? tripRef.trip_id : undefined,
    tripRevision: isObject(tripRef) && typeof tripRef.revision === "number" ? tripRef.revision : undefined,
    tripContextId: typeof result.trip_context_id === "number" ? result.trip_context_id : 1,
    expiresAt, parameters: isObject(result.parameters) ? result.parameters : {},
  };
}

const valueFor = (row: Candidate, label: string) => row.fields.find(field => field.label === label)?.value;
const sourceLabels = new Set(["数据来源", "查询时间"]);
const railFactLabels = new Set(["查询日期", "出发站", "到达站", "出发时间", "到达时间", "运行时长", ...sourceLabels]);

function parsePrice(field: Field): Price | undefined {
  const parts = /^(\d+(?:\.\d+)?)\s+([A-Z]{3})(?:\s+·|$)/.exec(field.value);
  return parts && Number.isFinite(Number(parts[1])) ? {
    value: Number(parts[1]), currency: parts[2], label: field.label,
  } : undefined;
}

function prices(kind: QueryKind, row: Candidate) {
  const fields = kind === "rail" ? row.fields.filter(field => !railFactLabels.has(field.label))
    : row.fields.filter(field => field.label === (kind === "flight" ? "单人基础票价" : "整段参考总价"));
  return fields.flatMap(field => {
    const price = parsePrice(field);
    return price ? [price] : [];
  });
}

function availablePriceBases(kind: QueryKind, cards: Candidate[]) {
  const bases = new Map<string, string>();
  for (const row of cards) {
    for (const price of prices(kind, row)) {
      const identifier = JSON.stringify([price.label, price.currency]);
      bases.set(identifier, price.label + " · " + price.currency);
    }
  }
  return [...bases.entries()];
}

function departures(row: Candidate) {
  return Date.parse(valueFor(row, "出发时间") ?? valueFor(row, "起飞时间") ?? "");
}

function duration(row: Candidate) {
  const proven = valueFor(row, "运行时长");
  const minutes = proven && /^(\d+) 分钟$/.exec(proven);
  if (minutes) return Number(minutes[1]);
  const arrival = Date.parse(valueFor(row, "到达时间") ?? "");
  const elapsed = (arrival - departures(row)) / 60_000;
  return Number.isFinite(elapsed) && elapsed >= 0 ? Math.floor(elapsed) : NaN;
}

function numericOrder(left: number, right: number) {
  if (!Number.isFinite(left)) return Number.isFinite(right) ? 1 : 0;
  if (!Number.isFinite(right)) return -1;
  return left - right;
}

function displayTime(value?: string) {
  if (!value) return "待核实";
  const millis = Date.parse(value);
  return Number.isFinite(millis) ? new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).format(millis) : value;
}

function JourneyFacts({ row, kind }: { row: Candidate; kind: "rail" | "flight" }) {
  const labels = kind === "rail" ? ["出发站", "到达站", "出发时间", "到达时间"] : ["出发机场", "到达机场", "起飞时间", "到达时间"];
  const handled = new Set([...labels, ...sourceLabels, "查询日期", "运行时长", "航空公司", "计价说明"]);
  const other = row.fields.filter(field => !handled.has(field.label));
  const minutes = duration(row);
  return <>
    {kind === "flight" && <p className="query-provider">航空公司 {valueFor(row, "航空公司") ?? "待核实"}</p>}
    <div className="query-journey">
      <div><time>{displayTime(valueFor(row, labels[2]))}</time><span>{valueFor(row, labels[0]) ?? "地点待核实"}</span></div>
      <div className="query-duration"><span>{Number.isFinite(minutes) ? minutes + " 分钟" : "历时待核实"}</span></div>
      <div><time>{displayTime(valueFor(row, labels[3]))}</time><span>{valueFor(row, labels[1]) ?? "地点待核实"}</span></div>
    </div>
    <dl className="query-facts">{other.map((field, index) => <div key={field.label + index}>
      <dt>{field.label}</dt><dd>{field.value}</dd>
    </div>)}</dl>
    {kind === "rail" && !other.some(field => /有票|无票|余 \d+ 张/.test(field.value)) &&
      <p className="query-provider">余票待核实</p>}
    {kind === "flight" && <p className="query-provider">{valueFor(row, "计价说明") ?? "税费及最终支付价待核实。"}</p>}
  </>;
}

function HotelPreview({ row, area }: { row: Candidate; area?: string }) {
  return <>
    <p>{valueFor(row, "地址") ?? (area ? area + " · 地址待核实" : "地址待核实")}</p>
    {["房型", "评分"].map(label => valueFor(row, label) && <span className="query-hotel__fact" key={label}>{valueFor(row, label)}</span>)}
    {valueFor(row, "预算符合性") && <p className="query-provider">是否符合预算待核实。</p>}
    <dl className="query-facts">
      {["每晚参考", "整段参考总价"].map(label => <div key={label}>
        <dt>{label}</dt><dd>{valueFor(row, label) ?? "待核实"}</dd>
      </div>)}
    </dl>
  </>;
}

function HotelDetails({ row, parameters, area }: {
  row: Candidate; parameters: QueryGroup["parameters"]; area?: string;
}) {
  const labels = new Set(["地址", "每晚参考", "整段参考总价", "预算符合性", "房型", "评分", ...sourceLabels]);
  const extra = row.fields.filter(field => !labels.has(field.label));
  return <>
    <h3>{row.title}</h3>
    <HotelPreview row={row} area={area} />
    {typeof parameters.check_in === "string" && typeof parameters.nights === "number" &&
      <p>{parameters.check_in} 入住，{parameters.nights} 晚
        {typeof parameters.rooms === "number" ? `，${parameters.rooms} 间房` : ""}</p>}
    <dl className="query-facts">{extra.map((field, index) => <div key={field.label + index}>
      <dt>{field.label}</dt><dd>{field.value}</dd>
    </div>)}</dl>
    <p className="query-provider">精确位置、税费及最终支付价待核实。</p>
  </>;
}

export function QueryCandidates({ group, kind, hotelArea, actionEnabled, selected, dispatching, onSelect, onAsk, onRefresh }: {
  group: QueryGroup;
  kind: QueryKind;
  hotelArea?: string;
  actionEnabled: boolean;
  selected: QueryTarget | null | undefined;
  dispatching: boolean;
  onSelect: (target: QueryTarget, title: string) => void;
  onAsk: (target: QueryTarget, title: string, request?: string) => void;
  onRefresh?: () => void;
}) {
  const [sort, setSort] = useState<Sort>("provider");
  const [requestedBasis, setRequestedBasis] = useState("");
  const [pricedOnly, setPricedOnly] = useState(false);
  const [detailId, setDetailId] = useState<string>();
  const bases = availablePriceBases(kind, group.cards);
  const basis = bases.some(([value]) => value === requestedBasis) ? requestedBasis : bases[0]?.[0];
  const priceFor = (row: Candidate) => prices(kind, row).find(price => JSON.stringify([price.label, price.currency]) === basis);
  const rows = group.cards.filter(row => !pricedOnly || priceFor(row));
  if (sort === "departure") rows.sort((a, b) => numericOrder(departures(a), departures(b)));
  if (sort === "duration") rows.sort((a, b) => numericOrder(duration(a), duration(b)));
  if (sort === "price") rows.sort((a, b) => numericOrder(priceFor(a)?.value ?? NaN, priceFor(b)?.value ?? NaN));
  const selectedId = selected?.query_id === group.id ? selected.candidate_id : undefined;
  const detail = rows.find(row => row.id === detailId) ?? rows.find(row => row.id === selectedId) ?? rows[0];
  const first = group.cards[0];
  const checkedAt = first && valueFor(first, "查询时间");
  const sources = [...new Set(group.cards.flatMap(row => {
    const source = valueFor(row, "数据来源");
    return source ? [source] : [];
  }))];

  function buttons(row: Candidate) {
    const target = { query_id: group.id, candidate_id: row.id };
    return <div className="query-actions">
      <button type="button" disabled={!actionEnabled || dispatching || row.id === selectedId} onClick={() =>
        onSelect(target, row.title)}>{row.id === selectedId ? "已选择" : "选择这项"}</button>
      <button type="button" disabled={!actionEnabled || dispatching} onClick={() =>
        onAsk(target, row.title)}>继续询问此结果</button>
      {kind === "flight" && row.id === selectedId && <button type="button" disabled={!actionEnabled || dispatching}
        onClick={() => onAsk(target, row.title, "这班飞机落地后怎么接驳？")}>让 Agent 规划接驳</button>}
      {kind === "rail" && row.id === selectedId && <button type="button" disabled={!actionEnabled || dispatching}
        onClick={() => onAsk(target, row.title, "请比较这趟车和当前查询中的其他车次。")}>让 Agent 比较车次</button>}
    </div>;
  }

  function hotelActions(row: Candidate) {
    const target = { query_id: group.id, candidate_id: row.id };
    return <div className="query-actions">
      <button type="button" disabled={!actionEnabled || dispatching} onClick={() =>
        onAsk(target, row.title, "请比较这家酒店和同次查询中的其它酒店。")}>让 Agent 比较</button>
      <button type="button" disabled={!actionEnabled || dispatching} onClick={() =>
        onAsk(target, row.title, "这家酒店到我的下一站怎么走？")}>查到景区路线</button>
      <button type="button" disabled={!actionEnabled || dispatching} onClick={() =>
        onAsk(target, row.title, "请先给出把这家酒店安排进行程的预览。")}>让 Agent 预览住宿安排</button>
    </div>;
  }

  return <section className="query-candidates" data-query-id={group.id} aria-label="当前返回结果">
    <div className="query-candidates__heading">
      <div><h2>当前返回结果</h2><p>{group.cards.length} 项
        {checkedAt ? ` · 查询于 ${displayTime(checkedAt)}` : ""}
        {sources.length ? ` · 来源 ${sources.join("、")}` : ""}</p></div>
      {!actionEnabled && <p className="query-provider">这组结果可查看。选择和续问需要当前旅行范围内的有效结果。</p>}
      {onRefresh && <button type="button" disabled={dispatching} onClick={onRefresh}>按原条件重新查询</button>}
    </div>
    {group.cards.length > 0 && <div className="query-filters">
      <label>排序<select value={sort} onChange={event => setSort(event.currentTarget.value as Sort)}>
        <option value="provider">查询返回顺序</option>
        {kind !== "hotel" && <><option value="departure">出发时间</option><option value="duration">旅行历时</option></>}
        <option value="price" disabled={!bases.length}>同口径价格</option>
      </select></label>
      {bases.length > 0 && <>
        <label>价格口径<select value={basis} onChange={event => setRequestedBasis(event.currentTarget.value)}>
          {bases.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select></label>
        <label className="query-check"><input type="checkbox" checked={pricedOnly}
          onChange={event => setPricedOnly(event.currentTarget.checked)} />只看此口径有报价的结果</label>
      </>}
    </div>}
    <div className={kind === "hotel" ? "query-hotel-results" : undefined}>
      <div className="query-list">
        {rows.map(row => <article key={row.id} className="query-candidate" data-candidate-id={row.id}>
          <h3>{row.title}</h3>
          {kind === "hotel" ? <><HotelPreview row={row} area={hotelArea} /><button type="button" aria-expanded={detail?.id === row.id}
            onClick={() => setDetailId(row.id)}>查看住宿详情</button>
            {detail?.id === row.id && <aside className="query-hotel__inline" aria-label={row.title + "详情"}>
              <HotelDetails row={row} parameters={group.parameters} area={hotelArea} />
              {hotelActions(row)}
            </aside>}</> : <JourneyFacts row={row} kind={kind} />}
          {buttons(row)}
        </article>)}
        {!rows.length && <p className="query-provider">{group.cards.length ? "当前筛选条件下没有候选。" : "本次未返回候选。"}</p>}
      </div>
      {kind === "hotel" && detail && <aside id="query-hotel-details" className="query-hotel__details" aria-label={detail.title + "详情"}>
        <HotelDetails row={detail} parameters={group.parameters} area={hotelArea} />
        {hotelActions(detail)}
      </aside>}
    </div>
  </section>;
}
