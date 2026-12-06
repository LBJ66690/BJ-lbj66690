import { memo, useEffect, useRef, useState, type ReactNode } from "react";
import type { RunView } from "../state/runReducer";
import { safeLink } from "./chatBehavior";
import { MarkdownBody } from "./MarkdownBody";
import { ResultExtras } from "./ResultExtras";
import { ToolActivity } from "./ToolActivity";

export type ChatMessage = Readonly<{
  id: string;
  role: "user" | "assistant";
  text: string;
  runId?: string;
  state?: RunView["state"];
  result?: RunView["result"];
  canRegenerate?: boolean;
}>;

export type RenderChatResult = (
  result: Readonly<Record<string, unknown>>, runId?: string,
) => ReactNode;

type MessageProps = {
  message: ChatMessage;
  active?: RunView | null;
  disabled: boolean;
  onEdit?: (text: string) => void;
  onRegenerate?: (runId: string) => void;
  renderResult?: RenderChatResult;
  legacyHref?: string;
};

const STATE_TEXT: Partial<Record<RunView["state"], string>> = {
  partial: "部分待核实", needs_input: "待你补充", failed: "查询未完成",
  cancelled: "已停止", interrupted: "已中断",
};

const TERMINAL_TEXT: Partial<Record<RunView["state"], string>> = {
  cancelled: "已停止本轮查询。", interrupted: "本轮查询已中断。",
  failed: "本轮查询未完成。", needs_input: "请补充本轮所需的旅行条件。",
  partial: "本轮有部分信息待核实。",
};

const RESULT_TITLES: Readonly<Record<string, string>> = {
  candidate_choices: "地点候选",
  itinerary: "行程草案",
  itinerary_preview: "行程预览",
  recheck: "行程核对",
  patch_preview: "修改预览",
  patch_receipt: "行程修改回执",
  task_suggestion: "旅行工具建议",
  task_submission: "已提交的旅行条件",
  structured_task: "查询结果",
  query_selection: "候选选择回执",
  trip_exports: "行程导出",
  export_result: "行程导出",
};

function fieldString(value: unknown) {
  return typeof value === "string" && value.trim() ? value : undefined;
}

function resultRecord(value: unknown): Readonly<Record<string, unknown>> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as Readonly<Record<string, unknown>> : null;
}

function labelForOptions(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap(item => {
    if (!item || typeof item !== "object") return [];
    const label = fieldString(item.label ?? item.title);
    const region = fieldString(item.region);
    return label ? [region ? label + "（" + region + "）" : label] : [];
  });
}

function ResultPreview({
  typed, legacyHref,
}: { typed: Readonly<Record<string, unknown>>; legacyHref?: string }) {
  const title = typeof typed.kind === "string" ? RESULT_TITLES[typed.kind] : undefined;
  const options = labelForOptions(typed.options);
  const cards = Array.isArray(typed.cards) ? typed.cards.flatMap((item: unknown) => {
    const card = resultRecord(item);
    const title = fieldString(card?.title);
    if (!card || !title) return [];
    const fields = Array.isArray(card.fields) ? card.fields.flatMap((item: unknown) => {
      const field = resultRecord(item);
      if (!field) return [];
      const label = fieldString(field.label);
      const value = typeof field.value === "number" ? String(field.value) : fieldString(field.value);
      return label && value ? [{ label, value }] : [];
    }) : [];
    return [{ title, fields }];
  }) : [];
  const detail = fieldString(typed.title ?? typed.reason);
  if (!title) return ["answer", "error", "clarification", "cancelled", "taxi_quote"].includes(String(typed.kind))
    ? null : <p className="react-chat__result">暂不支持此卡片。</p>;
  return <section className="react-chat__result" aria-label={title}>
    <h3>{title}</h3>
    {detail && <p>{detail}</p>}
    {options.length > 0 && <ul>{options.map((label, index) => <li key={index}>{label}</li>)}</ul>}
    {cards.map(({ title, fields }, index) => <div className="react-chat__record" key={index}>
      <strong>{title}</strong>
      {fields.length > 0 && <dl>{fields.map(({ label, value }, fieldIndex) =>
        <div key={fieldIndex}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>}
    </div>)}
    {legacyHref && <a href={legacyHref}>打开完整结果并继续操作</a>}
  </section>;
}

function Sources({ sources }: { sources?: NonNullable<RunView["result"]>["sources"] }) {
  const labels: Record<string, string> = {
    kb: "本地知识库", local_kb: "本地知识库", official: "官方原文", official_notice: "官方原文",
    supplier: "供应商回执", provider: "供应商回执", web: "网络线索", web_search: "网络线索",
    history: "历史游客经验", fixture: "离线资料",
  };
  const list = (sources ?? []).flatMap(item => {
    const raw = fieldString(item.url ?? item.source_url);
    const href = raw && safeLink(raw);
    const name = fieldString(item.title ?? item.label ?? item.publisher) ?? (href ? new URL(href).hostname : undefined);
    if (!name) return [];
    const scope = labels[String(item.scope ?? item.source_scope ?? item.kind)] ?? fieldString(item.source_type);
    return [{ href, name, metadata: [scope, fieldString(item.applicable_at ?? item.checked_at ?? item.published_at),
      item.needs_verification === true ? "待核实" : undefined].filter(Boolean).join(" · ") }];
  });
  if (!list.length) return null;
  return <details className="react-chat__sources">
    <summary>参考资料（{list.length}）</summary>
    <ul>{list.map(({ href, name, metadata }, index) => <li key={index}>
      {href ? <a href={href} target="_blank" rel="noopener noreferrer">{name}</a> : name}
      {metadata && <span> · {metadata}</span>}
    </li>)}</ul>
  </details>;
}

function CopyAction({ text }: { text: string }) {
  const [note, setNote] = useState<string>();
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  return <span className="react-chat__copy">
    <button type="button" onClick={async () => {
      try {
        await navigator.clipboard.writeText(text);
        setNote("已复制");
      } catch {
        setNote("复制失败，请手动选择文字。");
      }
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setNote(undefined), 2200);
    }}>复制</button>
    {note && <span role="status">{note}</span>}
  </span>;
}

export const MessageRow = memo(function MessageRow({
  message, active, disabled, onEdit, onRegenerate, renderResult, legacyHref,
}: MessageProps) {
  const user = message.role === "user";
  const state = active?.state ?? message.state;
  const result = active ? active.result : message.result;
  const running = state === "running";
  const runId = active?.scope.runId ?? message.runId;
  const terminalText = state ? TERMINAL_TEXT[state] : undefined;
  const text = result?.assistant_text ?? (message.text || (running ? "" : terminalText ?? ""));
  const regenerable = Boolean(
    !running && runId && onRegenerate && result?.result?.kind !== "task_submission" &&
      (active?.canRegenerate ?? message.canRegenerate) !== false,
  );
  const typed = result?.result;
  const businessControls = typed && !running ? renderResult?.(typed, runId) : null;
  const qualifications = Array.from(new Set((result?.uncertainties ?? []).filter(note =>
    /[\u3400-\u9fff]/.test(note) && !/[a-z]+_[a-z]|businessData|\b(?:PASS|FAIL|BLOCKED|SKIPPED|timeout)\b/i.test(note) &&
    !text.includes(note),
  )));
  return <article className={`react-chat__message react-chat__message--${message.role}`}
    aria-label={user ? "你的消息" : "黔游回复"} data-message-id={runId ? "run:" + runId : message.id}
    data-run-id={runId}>
    {!user && <div className="react-chat__message-heading">
      <span className="react-chat__assistant-sign" aria-hidden="true">黔</span>
      <span>黔游</span>
      {running && <span className="react-chat__pending-label">
        {active?.candidate ? "正在生成，内容待核对" : "正在生成回答"}
      </span>}
      {!running && state && STATE_TEXT[state] && <span className="react-chat__pending-label">{STATE_TEXT[state]}</span>}
    </div>}
    {!user && <ToolActivity tools={active?.tools} activity={active?.activity} completed={result?.tool_activity} state={state}/>}
    {user ? <div className="react-chat__user-body">{text}</div>
      : running ? active?.candidate?.text && <div className="react-chat__candidate" aria-live="off">{active.candidate.text}</div>
        : text && <MarkdownBody text={text}/>}
    {!running && typed && <>
      <ResultPreview typed={typed} legacyHref={businessControls ? undefined : legacyHref}/>
      <ResultExtras result={typed}/>
    </>}
    {businessControls}
    {qualifications.length > 0 && <details className="react-chat__qualifications">
      <summary>待核实（{qualifications.length}）</summary>
      <ul>{qualifications.map(note => <li key={note}>{note}</li>)}</ul>
    </details>}
    {!running && <Sources sources={result?.sources}/>}
    {!running && <div className="react-chat__message-actions">
      {text && <CopyAction text={text}/>}
      {user && onEdit && <button type="button" onClick={() => onEdit(text)}>编辑后再发送</button>}
      {regenerable && <button type="button" disabled={disabled} onClick={() => onRegenerate?.(runId ?? "")}>重新生成</button>}
    </div>}
  </article>;
});
