import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { ApiError, describeError, segment } from "../api/client";
import { watchRun } from "../api/sse";
import type { Conditions, Conversation as ConversationInfo, Message, Page, Run, Trip, TripRef } from "../api/types";
import { ChatPage, type ReasoningEffort } from "../chat/ChatPage";
import type { RunView } from "../state/runReducer";
import { makeTimeline, mergePage } from "../state/timeline";
import { useSession } from "./AuthBoundary";
import type { ManualMode } from "../chat/Composer";
import { emptyConditions, readConditionPatch, TravelConditions } from "../chat/TravelConditions";
import { kindForTask, kinds, record, suggestions, workbenchPath, workbenchTitles, type ResultTarget } from "../workbenches/navigation";
import { useWorkbenchDraft } from "../workbenches/useWorkbenchDraft";

const suggestionLabels: Record<string, string> = {
  ready: "等待确认", waiting: "等待先选定前一项查询结果", submitted: "已提交", running: "查询中",
  recorded: "已保存查询条件", completed: "查询已完成", partial: "部分待核实", failed: "查询失败",
  cancelled: "已取消", expired: "建议已过期",
};

type Props = {
  conversationId?: string; initialTitle?: string; draft: string;
  onDraftChange: (text: string) => void; onDraftAccepted: (text: string) => void; creatingConversation: boolean;
  scrollPositions: Map<string, number>; onUsedBinding: (trip: TripRef) => void;
  onCreate: (text?: string, effort?: ReasoningEffort, mode?: ManualMode) => Promise<void>;
  trip: Trip | null; binding: TripRef | null; onBind: () => void; onCloseTrip: () => void; onAfterRun: () => void;
  resultTarget?: ResultTarget; onClearResultTarget: () => void;
};
type Request = { id: string; text?: string; runId?: string; version?: number;
  extras?: Record<string, unknown>; trip?: TripRef };
type History = { loading: boolean; messages: Message[]; runs: Run[]; cursor: string | null };
type HistoryEvent = { type: "initial" | "more" | "refresh"; page: Page<Message>; runs?: Run[] }
  | { type: "pending"; message?: Message; run: Run }
  | { type: "terminal"; view: RunView } | { type: "failed" };

function historyReducer(state: History, event: HistoryEvent): History {
  switch (event.type) {
    case "initial":
      return { loading: false, messages: event.page.items, runs: event.runs ?? [], cursor: event.page.next_cursor ?? null };
    case "more":
      return { ...state, messages: mergePage(event.page.items, state.messages, item => item.id),
        cursor: event.page.next_cursor ?? null };
    case "refresh":
      return { ...state, messages: mergePage(state.messages, event.page.items, item => item.id),
        runs: event.runs ?? state.runs };
    case "pending":
      return { ...state, messages: event.message ? mergePage(state.messages, [event.message], item => item.id) : state.messages,
        runs: mergePage([event.run], state.runs, item => item.run_id) };
    case "terminal":
      return { ...state, runs: state.runs.map(run => run.run_id === event.view.scope.runId ? {
        ...run, state: event.view.state, result: event.view.result, can_regenerate: event.view.canRegenerate,
      } : run) };
    case "failed":
      return { ...state, loading: false };
  }
}

export function Conversation(props: Props) {
  const { owner, api } = useSession();
  const { conversationId, onDraftChange, onDraftAccepted, onUsedBinding, binding, trip } = props;
  const base = conversationId ? "/conversations/" + segment(conversationId) : null;
  const location = useLocation();
  const navigate = useNavigate();
  const [title, setTitle] = useState(props.initialTitle);
  const [effort, setEffort] = useState<ReasoningEffort>(() => {
    const initial = (location.state as { effort?: ReasoningEffort } | null)?.effort;
    return initial ?? "max";
  });
  const [history, dispatch] = useReducer(historyReducer, {
    loading: Boolean(base), messages: [], runs: [], cursor: null,
  });
  const [conditions, setConditions] = useState<Conditions>();
  const [conditionDraft, setConditionDraft] = useWorkbenchDraft(conversationId ?? "", "chat-conditions",
    emptyConditions, conditions ? "context:" + (conditions.trip_context_id ?? 1) : undefined);
  const [manualMode, setManualMode] = useState<ManualMode>(() =>
    (location.state as { mode?: ManualMode } | null)?.mode ?? "");
  const [runId, setRunId] = useState<string>();
  const [view, setView] = useState<RunView>();
  const [connection, setConnection] = useState("connecting");
  const [issue, setIssue] = useState<string>();
  const [working, setWorking] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [dismissing, setDismissing] = useState<string>();
  const [retry, setRetry] = useState<Request>();
  const live = useRef(false);
  const inFlight = useRef(false);
  const olderInFlight = useRef(false);
  const finished = useRef(props.onAfterRun);
  finished.current = props.onAfterRun;
  const firstMessage = useRef((location.state as { firstMessage?: string } | null)?.firstMessage);

  const refresh = useCallback(async (initial = false, signal?: AbortSignal) => {
    if (!base) return [];
    const [page, runs, current] = await Promise.all([
      api<Page<Message>>(base + "/messages?limit=30", { signal }),
      api<Page<Run>>(base + "/runs?limit=100", { signal }),
      api<Conditions>(base + "/state", { signal }),
    ]);
    if (!live.current || signal?.aborted) return [];
    setConditions(current);
    dispatch({ type: initial ? "initial" : "refresh", page, runs: runs.items });
    return runs.items;
  }, [api, base]);

  useEffect(() => {
    live.current = true;
    const controller = new AbortController();
    if (base) {
      void refresh(true, controller.signal).then(rows => {
        const active = rows.find(item => item.state === "running");
        if (active?.run_id && live.current && !controller.signal.aborted) setRunId(active.run_id);
      }).catch(error => {
        if (controller.signal.aborted) return;
        dispatch({ type: "failed" });
        setIssue(describeError(error));
      });
      if (!props.initialTitle) {
        void api<ConversationInfo>(base, { signal: controller.signal }).then(item => {
          if (!controller.signal.aborted) setTitle(item.title);
        }).catch(() => {});
      }
    }
    return () => { live.current = false; controller.abort(); };
  }, [base, api, refresh]);

  useEffect(() => {
    if (!runId || !conversationId) return;
    return watchRun(api, { ownerId: owner.id, conversationId, runId }, (value, connectionState) => {
      if (!live.current) return;
      if (connectionState === "unavailable") {
        setRunId(undefined);
        setView(undefined);
        setStopping(false);
        setIssue("当前运行无法访问，已重新读取会话。");
        void refresh().then(rows => {
          const next = rows.find(row => row.state === "running" && row.run_id !== runId);
          if (live.current && next) setRunId(next.run_id);
        }).catch(error => { if (live.current) setIssue(describeError(error)); });
        return;
      }
      setView(value);
      setConnection(connectionState);
    }, terminal => {
      if (!live.current) return;
      dispatch({ type: "terminal", view: terminal });
      setStopping(false);
      void refresh().catch(error => setIssue(describeError(error)));
      finished.current();
    });
  }, [api, owner.id, conversationId, runId, refresh]);

  const attach = useCallback((run: Pick<Run, "run_id" | "message_id">, request: Request) => {
    const message: Message | undefined = request.text && !request.runId && run.message_id ? {
      id: run.message_id, role: "user", content: request.text, created_at: new Date().toISOString(),
    } : undefined;
    dispatch({ type: "pending", message, run: { ...run, state: "running", result: null } });
    if (request.trip) onUsedBinding(request.trip);
    if (request.extras?.form_patch) setConditionDraft(emptyConditions);
    if (request.extras?.skill) setManualMode("");
    setView(undefined);
    setRunId(run.run_id);
    setRetry(undefined);
    if (request.text && !request.extras?.choice_action) onDraftAccepted(request.text);
  }, [onDraftAccepted, onUsedBinding, setConditionDraft]);

  const runState = view?.state;
  const dispatchRequest = useCallback(async (request: Request) => {
    if (!base || inFlight.current || (runId && (!runState || runState === "running"))) return;
    inFlight.current = true;
    setWorking(true);
    setIssue(undefined);
    try {
      const attempt = await api<Pick<Run, "run_id" | "message_id">>(
        request.runId ? "/runs/" + segment(request.runId) + "/regenerate" : base + "/messages", {
          method: "POST", version: request.version,
          body: request.runId ? { client_request_id: request.id } : {
            client_request_id: request.id, text: request.text, ...request.extras,
          },
        });
      if (live.current) attach(attempt, request);
      else if (request.text && !request.extras?.choice_action) onDraftAccepted(request.text);
    } catch (error) {
      if (!live.current) return;
      if (error instanceof ApiError && (error.status === 0 || error.status >= 500)) {
        const retained = await api<Page<Run>>(base + "/runs?limit=1&client_request_id=" + segment(request.id))
          .catch(() => null);
        if (!live.current) return;
        if (retained?.items[0]) { attach(retained.items[0], request); return; }
        setRetry(request);
      }
      setIssue(describeError(error));
      if (error instanceof ApiError && [409, 410].includes(error.status)) {
        void refresh().then(rows => {
          const active = rows.find(item => item.state === "running");
          if (active && live.current) setRunId(active.run_id);
        }).catch(() => {});
      }
    } finally {
      inFlight.current = false;
      if (live.current) setWorking(false);
    }
  }, [api, attach, base, onDraftAccepted, refresh, runId, runState]);

  async function send(text: string) {
    const value = text.trim();
    if (!value) return;
    if (!base) {
      await props.onCreate(value, effort, manualMode).catch(error => setIssue(describeError(error)));
      return;
    }
    const target = props.resultTarget;
    const form = readConditionPatch(target ? emptyConditions : conditionDraft);
    if (form.issue) {
      setIssue(form.issue);
      return;
    }
    if (!target && form.patch && form.patch.form_version !== conditions?.version) {
      setIssue("旅行条件版本已变化。请打开旅行条件核对后再发送。");
      return;
    }
    await dispatchRequest({
      id: crypto.randomUUID(), text: value, trip: binding ?? undefined,
      version: form.patch?.form_version,
      extras: { entry_point: target ? "controlled_action" : "chat",
        ...(target ? { result_action: { ...target, action: "ask" } } : {}),
        ...(!target && manualMode ? { skill: manualMode } : {}),
        ...(form.patch ? { form_patch: form.patch } : {}),
        ...(effort ? { reasoning_effort: effort } : {}),
        ...(binding ? { trip_ref: binding } : {}) },
    });
  }

  useEffect(() => {
    if (!base || history.loading || runId || !firstMessage.current) return;
    const content = firstMessage.current;
    firstMessage.current = undefined;
    navigate(location.pathname, { replace: true, state: null });
    void send(content);
  }, [history.loading, runId]);

  async function loadOlder() {
    if (!base || !history.cursor || olderInFlight.current) return;
    olderInFlight.current = true;
    try {
      const page = await api<Page<Message>>(base + "/messages?limit=30&cursor=" + segment(history.cursor));
      if (live.current) dispatch({ type: "more", page });
    } catch (error) {
      if (live.current) setIssue(describeError(error));
    } finally { olderInFlight.current = false; }
  }

  async function stop() {
    if (!view || view.state !== "running" || stopping) return;
    setStopping(true);
    try { await api("/runs/" + segment(view.scope.runId) + "/cancel", { method: "POST" }); }
    catch (error) { if (live.current) { setIssue(describeError(error)); setStopping(false); } }
  }

  const dismissSuggestion = useCallback(async (id: string) => {
    if (!base || dismissing) return;
    setDismissing(id);
    setIssue(undefined);
    try {
      await api(base + "/suggestions/" + segment(id) + "/cancel", { method: "POST", body: {} });
      await refresh();
    } catch (error) {
      if (live.current) {
        setIssue(describeError(error));
        void refresh().catch(() => {});
      }
    } finally {
      if (live.current) setDismissing(undefined);
    }
  }, [api, base, dismissing, refresh]);

  const currentResult = useCallback((result: Readonly<Record<string, unknown>>, id?: string) => {
    if (!id) return null;
    const waiting = conditions?.waiting_choice;
    const options = result.kind === "candidate_choices" && Array.isArray(result.options) ? result.options : [];
    const valid = waiting?.run_id === id && waiting.status === "waiting" && Date.parse(waiting.expires_at) > Date.now();
    const taskKind = result.kind === "structured_task" || result.kind === "task_submission"
      ? kindForTask(result.task_type) : undefined;
    const proposed = suggestions(result);
    const itinerary = record(result.itinerary_draft) ?? (result.kind === "itinerary" ? result : undefined);
    const report = record(result.report);
    const draftId = itinerary?.draft_id;
    const tripId = result.trip_id ?? report?.trip_id;
    const revision = result.revision ?? result.base_revision ?? result.saved_revision ?? report?.base_revision;
    const correction = ["patch_preview", "patch_receipt", "recheck", "itinerary_preview"].includes(String(result.kind))
      && typeof tripId === "string" && typeof revision === "number";
    const itineraryQuery = { run: id,
      ...(typeof draftId === "string" ? { draft: draftId } : {}),
      ...(typeof tripId === "string" && typeof revision === "number" ? { trip: tripId, revision: String(revision) } : {}) };
    if (!taskKind && !proposed.length && !itinerary && !correction && !result.map_search && !options.length) return null;
    return <div className="compat-actions">
      {valid && options.map((option: { id?: unknown; label?: unknown }) => {
        const { id: candidate, label } = option;
        if (typeof candidate !== "string" || typeof label !== "string" || !waiting.options.some(x => x.id === candidate)) return null;
        return <button key={candidate} type="button" disabled={working || runState === "running"}
          onClick={() => { void dispatchRequest({ id: crypto.randomUUID(), text: label, version: conditions?.version,
            extras: { choice_action: { run_id: id, candidate_id: candidate }, entry_point: "controlled_action" } }); }}>
          {label}
        </button>;
      })}
      {taskKind && <Link to={workbenchPath(taskKind, conversationId, { run: id })}>在{workbenchTitles[taskKind]}查看</Link>}
      {Boolean(result.map_search) && <Link to={workbenchPath("map", conversationId, { places: id })}>在地图上选点</Link>}
      {(itinerary || correction) && <Link to={workbenchPath("itinerary", conversationId, itineraryQuery)}>查看行程与操作</Link>}
      {proposed.map(suggestion => {
        const kind = kindForTask(suggestion.task_type);
        const suggestionId = String(suggestion.suggestion_id);
        if (!kind) return null;
        const status = conditions?.suggestion_states?.[suggestionId];
        return <section key={suggestionId} className="react-chat__suggestion" aria-label={workbenchTitles[kind] + "建议"}
          data-suggestion-id={suggestionId}>
          <strong>{workbenchTitles[kind]}建议</strong>
          {typeof suggestion.reason === "string" && <p>{suggestion.reason}</p>}
          <p role="status">{status ? (suggestionLabels[status] ?? "当前不可提交") : "当前不可提交"}</p>
          <div className="compat-actions">
            {status === "ready" && <Link to={workbenchPath(kind, conversationId, { source: id, suggestion: suggestionId })}>
              核对并打开
            </Link>}
            {(status === "ready" || status === "waiting") && <button type="button" disabled={Boolean(dismissing)}
              onClick={() => { void dismissSuggestion(suggestionId); }}>{dismissing === suggestionId ? "正在取消" : "取消建议"}</button>}
          </div>
        </section>;
      })}
    </div>;
  }, [conditions, conversationId, dismissing, dismissSuggestion, dispatchRequest, runState, working]);
  const regenerate = useCallback((id: string) => {
    void dispatchRequest({ id: crypto.randomUUID(), runId: id });
  }, [dispatchRequest]);
  const tools = kinds.map(kind => ({ label: workbenchTitles[kind], href: workbenchPath(kind, conversationId) }));
  const isBusy = working || props.creatingConversation || (Boolean(runId) && !view);
  const status = connection === "recovering" && runId ? "连接中断，正在从已读位置恢复…" : undefined;
  const visibleRun = view?.scope.runId;
  const timeline = useMemo(() => makeTimeline(history.messages, history.runs, visibleRun),
    [history.messages, history.runs, visibleRun]);

  return <ChatPage conversationId={conversationId ?? null} title={props.initialTitle ?? title}
    messages={timeline} activeRun={view}
    historyLoading={history.loading} hasMore={Boolean(history.cursor)} onLoadMore={loadOlder}
    busy={isBusy} stopping={stopping} error={issue} status={status}
    draft={props.draft} onDraftChange={onDraftChange} effort={effort} onEffortChange={setEffort}
    onSubmit={send} onCancel={() => { void stop(); }}
    onRetry={retry ? () => { void dispatchRequest(retry); } : undefined}
    onRegenerate={regenerate} onEdit={onDraftChange} onNewConversation={() => { void props.onCreate(); }}
    tools={tools} scrollPositions={props.scrollPositions} renderResult={currentResult}
    focusRun={(location.state as { focusRun?: string } | null)?.focusRun}
    manualMode={manualMode} onModeChange={setManualMode}
    association={props.resultTarget && <div className="compat-actions react-chat__association">
      <span>这条消息会关联所选查询结果。</span>
      <button type="button" onClick={props.onClearResultTarget}>取消关联</button>
    </div>}
    tripDetail={trip && <section className="trip-detail" aria-label="已保存行程">
      <div><h2>{trip.title || trip.destination || "已保存行程"}</h2>
        <p>{[trip.start_date, trip.days && trip.days + "天", "版本 " + trip.revision].filter(Boolean).join(" · ")}</p>
      </div>
      {binding?.trip_id === trip.trip_id ? <span>下一条消息使用此行程</span>
        : <button type="button" onClick={props.onBind}>继续讨论此行程</button>}
      <Link to={workbenchPath("itinerary", conversationId, { trip: trip.trip_id, revision: String(trip.revision) })}>
        查看、修改或导出行程
      </Link>
      <button type="button" onClick={props.onCloseTrip}>关闭行程</button>
    </section>}>
    {conditions && <TravelConditions state={conditions} draft={conditionDraft} onChange={setConditionDraft}
      disabled={isBusy || runState === "running"} />}
  </ChatPage>;
}

