import { useCallback, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import type { RunView } from "../state/runReducer";
import { sameConversationRun, type ReasoningEffort } from "./chatBehavior";
import { Composer, type ManualMode, type TravelToolLink } from "./Composer";
import { MessageRow, type ChatMessage, type RenderChatResult } from "./MessageRow";
import "./chat.css";

export type { ChatMessage, RenderChatResult, ReasoningEffort, TravelToolLink };

type TripLink = Readonly<{ id: string; title: string; href?: string }>;

export type ChatPageProps = Readonly<{
  conversationId: string | null;
  title?: string;
  messages: readonly ChatMessage[];
  activeRun?: RunView | null;
  historyLoading?: boolean;
  hasMore?: boolean;
  onLoadMore?: () => Promise<unknown> | void;
  busy?: boolean;
  stopping?: boolean;
  error?: string | null;
  status?: string | null;
  draft: string;
  onDraftChange: (text: string) => void;
  effort: ReasoningEffort;
  onEffortChange: (value: ReasoningEffort) => void;
  onSubmit: (text: string) => Promise<unknown> | void;
  onCancel?: () => void;
  onRetry?: () => void;
  onRegenerate?: (runId: string) => void;
  onEdit?: (text: string) => void;
  onNewConversation?: () => void;
  trip?: TripLink | null;
  tripDetail?: ReactNode;
  children?: ReactNode;
  renderResult?: RenderChatResult;
  legacyHref?: string;
  tools?: readonly TravelToolLink[];
  scrollPositions?: Map<string, number>;
  focusRun?: string;
  association?: ReactNode;
  manualMode?: ManualMode;
  onModeChange?: (value: ManualMode) => void;
}>;

const EXAMPLES = [
  { title: "从贵阳出发", prompt: "第一次到贵阳，想慢慢逛一天，有哪些地方可以顺路走？" },
  { title: "安排同行长辈", prompt: "带长辈去黄果树，行程怎么安排能少走一点路？" },
  { title: "雨天怎么游", prompt: "如果在贵阳遇到下雨，有哪些适合慢慢逛的室内去处？" },
] as const;

const BOTTOM_DISTANCE = 80;
const EMPTY_REPLY: ChatMessage = { id: "active-reply", role: "assistant", text: "" };

function atBottom(element: HTMLElement) {
  return element.scrollHeight - element.clientHeight - element.scrollTop <= BOTTOM_DISTANCE;
}

type Anchor = { id: string; offset: number; firstMessage: string | undefined };

function messageNodes(element: HTMLElement) {
  return Array.from(element.querySelectorAll<HTMLElement>("[data-message-id]"));
}

function scrollAnchor(element: HTMLElement, firstMessage: string | undefined): Anchor | null {
  const top = element.getBoundingClientRect().top;
  const first = messageNodes(element).find(node => node.getBoundingClientRect().bottom > top);
  return first?.dataset.messageId
    ? { id: first.dataset.messageId, offset: first.getBoundingClientRect().top - top, firstMessage }
    : null;
}

export function ChatPage({
  conversationId, title, messages, activeRun, historyLoading, hasMore, onLoadMore, busy, stopping,
  error, status, draft, onDraftChange, effort, onEffortChange, onSubmit, onCancel, onRetry,
  onRegenerate, onEdit, trip, tripDetail, children, renderResult, legacyHref, tools, scrollPositions, focusRun,
  association, manualMode, onModeChange,
}: ChatPageProps) {
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const logRef = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);
  const anchor = useRef<Anchor | null>(null);
  const localPositions = useRef(new Map<string, number>());
  const positions = scrollPositions ?? localPositions.current;
  const toRestore = useRef<number | undefined>(undefined);
  const [away, setAway] = useState(false);
  const [editingFor, setEditingFor] = useState<string | null>(null);
  const focusedRun = useRef<string | undefined>(undefined);
  const run = sameConversationRun(conversationId, activeRun);
  const running = run?.state === "running";
  const hasRunRow = Boolean(run && messages.some(message => message.role === "assistant" && message.runId === run.scope.runId));
  const isEmpty = !historyLoading && !messages.length && !run;

  function updatePosition() {
    const element = logRef.current;
    if (!element) return;
    pinned.current = atBottom(element);
    setAway(!pinned.current);
    if (conversationId) positions.set(conversationId, element.scrollTop);
  }

  useLayoutEffect(() => {
    anchor.current = null;
    toRestore.current = conversationId ? positions.get(conversationId) : undefined;
    pinned.current = true;
    setAway(false);
  }, [conversationId, positions]);

  useLayoutEffect(() => {
    const element = logRef.current;
    if (!element) return;
    if (focusRun && focusRun !== focusedRun.current && !historyLoading) {
      const node = messageNodes(element).find(item => item.dataset.runId === focusRun);
      if (node) {
        focusedRun.current = focusRun;
        toRestore.current = undefined;
        element.scrollTop += node.getBoundingClientRect().top - element.getBoundingClientRect().top;
        updatePosition();
        return;
      }
    }
    if (toRestore.current !== undefined && !historyLoading) {
      element.scrollTop = toRestore.current;
      toRestore.current = undefined;
      updatePosition();
      return;
    }
    if (anchor.current && !historyLoading && anchor.current.firstMessage !== messages[0]?.id) {
      const pending = anchor.current;
      const node = messageNodes(element).find(item => item.dataset.messageId === pending.id);
      if (node) {
        element.scrollTop += node.getBoundingClientRect().top - element.getBoundingClientRect().top - pending.offset;
      }
      anchor.current = null;
      updatePosition();
      return;
    }
    if (!pinned.current || historyLoading) return;
    const frame = window.requestAnimationFrame(() => {
      if (pinned.current) element.scrollTop = element.scrollHeight;
    });
    return () => window.cancelAnimationFrame(frame);
  }, [conversationId, run, messages, historyLoading, focusRun]);

  const edit = useCallback((text: string) => {
    setEditingFor(conversationId);
    if (onEdit) onEdit(text);
    else onDraftChange(text);
    inputRef.current?.focus();
  }, [conversationId, onEdit, onDraftChange]);

  return <section className={trip || tripDetail ? "react-chat react-chat--with-header" : "react-chat"}
    aria-label="旅行聊天" data-title={title}>
    {(trip || tripDetail) && <header className="react-chat__header" aria-label="关联行程">
      {trip && <div className="react-chat__trip">
        <span>关联行程</span>
        {trip.href ? <a href={trip.href} title={trip.title}>{trip.title}</a> : <strong title={trip.title}>{trip.title}</strong>}
      </div>}
      {tripDetail}
    </header>}
    <div className="react-chat__messages" ref={logRef} role="log" aria-label="聊天记录"
      aria-busy={Boolean(historyLoading)} onScroll={updatePosition} tabIndex={0}>
      <div className="react-chat__transcript">
        {historyLoading && !messages.length && <p className="react-chat__loading" role="status">正在加载会话…</p>}
        {hasMore && onLoadMore && <button type="button" className="react-chat__more" disabled={historyLoading}
          onClick={async () => {
            const pending = logRef.current && scrollAnchor(logRef.current, messages[0]?.id);
            anchor.current = pending;
            try {
              await onLoadMore();
              window.requestAnimationFrame(() => {
                if (anchor.current === pending) anchor.current = null;
              });
            } catch {
              if (anchor.current === pending) anchor.current = null;
            }
          }}>{historyLoading ? "正在加载更早消息…" : "加载更早消息"}</button>}
        {isEmpty && !error && <div className="react-chat__welcome">
          <h2>这次贵州，怎么走？</h2>
          <p>从你想去的地方开始。可以一起商量行程，也能核对天气、路线和交通。</p>
          <div className="react-chat__examples">
            {EXAMPLES.map(({ title: caption, prompt }) => <button type="button" key={caption} onClick={() => {
              onDraftChange(prompt);
              inputRef.current?.focus();
            }}><strong>{caption}</strong><span>{prompt}</span></button>)}
          </div>
        </div>}
        {messages.map(message => <MessageRow
          key={message.role === "assistant" && message.runId ? "run:" + message.runId : "msg:" + message.id}
          message={message}
          active={message.role === "assistant" && message.runId === run?.scope.runId ? run : null}
          disabled={running || Boolean(busy)}
          onEdit={edit}
          onRegenerate={onRegenerate}
          renderResult={renderResult}
          legacyHref={legacyHref}
        />)}
        {run && !hasRunRow && <MessageRow key={"run:" + run.scope.runId} message={EMPTY_REPLY} active={run}
          disabled={running || Boolean(busy)} onRegenerate={onRegenerate}
          renderResult={renderResult} legacyHref={legacyHref}/>}
      </div>
    </div>
    {away && <div className="react-chat__jump">
      <button type="button" onClick={() => {
        const element = logRef.current;
        if (element) element.scrollTop = element.scrollHeight;
        updatePosition();
      }}>回到底部</button>
    </div>}
    <Composer inputRef={inputRef} draft={draft} onDraftChange={onDraftChange}
      effort={effort} onEffortChange={onEffortChange}
      onSubmit={async text => { await onSubmit(text); setEditingFor(null); }}
      running={running} busy={busy} stopping={stopping} onCancel={onCancel} onRetry={onRetry}
      error={error} status={status} tools={tools} conditions={children}
      association={association} manualMode={manualMode} onModeChange={onModeChange}
      editing={Boolean(editingFor && editingFor === conversationId)} onEndEdit={() => setEditingFor(null)}/>
  </section>;
}
