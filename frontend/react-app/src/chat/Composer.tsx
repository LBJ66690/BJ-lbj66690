import { useId, useRef, type FormEvent, type ReactNode, type RefObject } from "react";
import { Link } from "react-router-dom";
import { REASONING_EFFORTS, shouldSendOnEnter, type ReasoningEffort } from "./chatBehavior";

export type TravelToolLink = Readonly<{ label: string; href: string }>;
export type ManualMode = "" | "weather" | "itinerary" | "export";

const EFFORT_LABELS: Record<ReasoningEffort, string> = {
  "": "跟随本机默认", low: "低", medium: "中", high: "高", xhigh: "很高", max: "最高",
};

type ComposerProps = {
  inputRef: RefObject<HTMLTextAreaElement | null>;
  draft: string;
  onDraftChange: (text: string) => void;
  effort: ReasoningEffort;
  onEffortChange: (value: ReasoningEffort) => void;
  onSubmit: (text: string) => Promise<unknown> | void;
  running: boolean;
  busy?: boolean;
  stopping?: boolean;
  onCancel?: () => void;
  onRetry?: () => void;
  error?: string | null;
  status?: string | null;
  tools?: readonly TravelToolLink[];
  conditions?: ReactNode;
  association?: ReactNode;
  manualMode?: ManualMode;
  onModeChange?: (value: ManualMode) => void;
  editing: boolean;
  onEndEdit: () => void;
};

export function Composer({
  inputRef, draft, onDraftChange, effort, onEffortChange, onSubmit, running, busy,
  stopping, onCancel, onRetry, error, status, tools = [], conditions, association, manualMode, onModeChange,
  editing, onEndEdit,
}: ComposerProps) {
  const textId = useId();
  const hintId = useId();
  const effortId = useId();
  const modeId = useId();
  const composing = useRef(false);
  const pending = useRef(false);

  async function send(event?: FormEvent) {
    event?.preventDefault();
    const text = draft.trim();
    if (!text || running || busy || pending.current || composing.current) return;
    pending.current = true;
    try {
      // Only the owning controller reconciles a successful POST and clears the draft.
      await onSubmit(text);
    } catch {
      // The owning controller reports request errors and retains the submitted text.
    } finally {
      pending.current = false;
    }
  }

  return <div className="react-chat__composer-dock">
    <div className="react-chat__composer-inner">
      {error && <div className="react-chat__error" role="alert">
        <span>{error}</span>
        {onRetry && <button type="button" onClick={onRetry} disabled={Boolean(busy || running)}>重试发送</button>}
      </div>}
      <form className="react-chat__composer" onSubmit={event => void send(event)} aria-label="发送旅行问题">
        {(tools.length > 0 || conditions) && <div className="react-chat__composer-context">
          {tools.length > 0 && <details className="react-chat__disclosure">
            <summary>旅行工具</summary>
            <nav aria-label="旅行工具" className="react-chat__tool-links">
              {tools.map(tool => <Link key={tool.label} to={tool.href}>{tool.label}</Link>)}
            </nav>
          </details>}
          {conditions && <details className="react-chat__disclosure react-chat__conditions">
            <summary>旅行条件</summary>
            <div className="react-chat__condition-content">{conditions}</div>
          </details>}
        </div>}
        {association}
        {editing && <div className="react-chat__editing">
          <span>编辑后作为新的消息发送。</span>
          <button type="button" onClick={onEndEdit}>结束编辑</button>
        </div>}
        <label className="react-chat__sr-only" htmlFor={textId}>输入旅行问题</label>
        <textarea
          ref={inputRef}
          id={textId}
          className="react-chat__input"
          maxLength={4000}
          rows={2}
          value={draft}
          placeholder="问问黔游，例如贵阳出发，三天怎么玩？"
          autoComplete="off"
          aria-describedby={hintId}
          onChange={event => onDraftChange(event.target.value)}
          onCompositionStart={() => { composing.current = true; }}
          onCompositionEnd={() => { composing.current = false; }}
          onKeyDown={event => {
            if (!shouldSendOnEnter(event.nativeEvent, composing.current)) return;
            event.preventDefault();
            void send();
          }}
        />
        <div className="react-chat__composer-actions">
          {onModeChange && <div className="react-chat__effort">
            <label htmlFor={modeId}>对话模式</label>
            <select id={modeId} value={manualMode} disabled={Boolean(association)}
              onChange={event => onModeChange(event.target.value as ManualMode)}>
              <option value="">自动选择</option>
              <option value="weather">查天气</option>
              <option value="itinerary">规划行程</option>
              <option value="export">导出已保存行程</option>
            </select>
          </div>}
          <div className="react-chat__effort">
            <label htmlFor={effortId}>思考程度</label>
            <select id={effortId} value={effort}
              onChange={event => onEffortChange(event.target.value as ReasoningEffort)}>
              {REASONING_EFFORTS.map(value => <option key={value} value={value}>{EFFORT_LABELS[value]}</option>)}
            </select>
          </div>
          <span className="react-chat__key-hint" id={hintId}>Enter 发送 · Shift+Enter 换行</span>
          {running && onCancel
            ? <button type="button" className="react-chat__stop" onClick={onCancel} disabled={Boolean(stopping)}>
              {stopping ? "正在停止" : "停止"}
            </button>
            : <button type="submit" className="react-chat__send"
              disabled={running || busy || !draft.trim()}>{busy ? "正在发送" : "发送"}</button>}
        </div>
      </form>
      {status && <p className="react-chat__run-status" role="status">{status}</p>}
    </div>
  </div>;
}
