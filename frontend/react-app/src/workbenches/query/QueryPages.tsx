import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError, describeError, segment } from "../../api/client";
import { watchRun } from "../../api/sse";
import type { Page, Run } from "../../api/types";
import { useSession } from "../../app/AuthBoundary";
import { useWorkbenchDraft } from "../useWorkbenchDraft";
import { useWorkbenchRun } from "../useWorkbenchRun";
import { QueryCandidates, readQueryGroup } from "./QueryCandidates";
import { TaskForm, type FieldError } from "./TaskForm";
import { createDraft, QUERY_PAGES, validateQuery, type Catalog, type QueryKind, type QueryPageProps, type QueryTarget,
  type Snapshot } from "./queryContract";
import "./query.css";

type QueryReceipt = { run_id: string };
type Attempt = { id: string; fingerprint: string };
type AttemptKind = "form" | "candidate" | "refresh";
const stateLabels = {
  running: "正在查询…", completed: "查询已完成。", partial: "部分信息待核实，请查看结果。",
  needs_input: "需要补充查询条件。", failed: "查询失败。", cancelled: "查询已取消。",
  interrupted: "查询中断。",
} as const;
const unavailableSuggestion = "这项建议已提交、过期或尚未就绪。可以返回聊天核对，也可继续查看已保存的结果。";
const formConflict = (error: unknown) => error instanceof ApiError && [403, 409, 410].includes(error.status);
const uncertainPost = (error: unknown) => error instanceof ApiError && (error.status === 0 || error.status >= 500);

function QueryPage({ kind, conversationId, tripRef, suggestion, onOpenChat, onAsk }: QueryPageProps & { kind: QueryKind }) {
  const config = QUERY_PAGES[kind];
  const { owner, api } = useSession();
  const [catalog, setCatalog] = useState<Catalog>();
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [formLoading, setFormLoading] = useState(true);
  const [catalogError, setCatalogError] = useState("");
  const [formError, setFormError] = useState("");
  const [fieldError, setFieldError] = useState<FieldError | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [actionPending, setActionPending] = useState(false);
  const [actionError, setActionError] = useState("");
  const [asked, setAsked] = useState<{ target: QueryTarget; text: string }>();
  const [formChanged, setFormChanged] = useState(false);
  const draftKind = kind + (suggestion ? ".suggestion." + suggestion.id : "");
  const draftScope = snapshot ? JSON.stringify([snapshot.trip_context_id ?? 1, tripRef ?? snapshot.trip_ref])
    : undefined;
  const [draft, setDraft] = useWorkbenchDraft(conversationId, draftKind, createDraft(kind, suggestion), draftScope);
  const [attempts, setAttempts] = useWorkbenchDraft<Partial<Record<AttemptKind, Attempt>>>(
    conversationId, draftKind + ".attempts", {}, draftScope);
  const [catalogAttempt, setCatalogAttempt] = useState(0);
  const { run, runId, busy, error: runError, attach, cancel, cancelling } = useWorkbenchRun(conversationId, kind, draftScope);
  const group = readQueryGroup(run, kind, conversationId);
  const [now, setNow] = useState(Date.now);
  const stateRequest = useRef<AbortController>(undefined);
  const writeRequest = useRef<AbortController>(undefined);
  const stopActionWatch = useRef<(() => void) | undefined>(undefined);
  const path = "/conversations/" + segment(conversationId);
  const suggestionId = suggestion?.id;

  const readForm = useCallback(async () => {
    stateRequest.current?.abort();
    const controller = stateRequest.current = new AbortController();
    const query = new URLSearchParams({ form_type: config.type });
    if (suggestionId) query.set("suggestion_id", suggestionId);
    setFormLoading(true);
    try {
      const next = await api<Snapshot>(path + "/state?" + query, { signal: controller.signal });
      if (controller.signal.aborted) return;
      setSnapshot(next);
      if (!next.form_context) setFormError("查询条件暂不可确认，请刷新核对。");
    } catch (error) {
      if (controller.signal.aborted) return;
      if (suggestionId && formConflict(error)) {
        const current = await api<Snapshot>(path + "/state", { signal: controller.signal }).catch(() => undefined);
        if (!controller.signal.aborted) {
          setSnapshot(previous => current ?? (previous && { ...previous, form_context: undefined }));
          setFormError(error instanceof ApiError && error.status === 403 ? describeError(error) : unavailableSuggestion);
        }
      } else {
        setSnapshot(current => current && { ...current, form_context: undefined });
        setFormError(describeError(error));
      }
    } finally {
      if (!controller.signal.aborted) setFormLoading(false);
    }
  }, [api, config.type, path, suggestionId]);

  useEffect(() => {
    if (kind === "flight") return;
    const controller = new AbortController();
    setCatalogError("");
    void api<Catalog>("/chat/task-options", { signal: controller.signal }).then(next => {
      if (!controller.signal.aborted) setCatalog(next);
    }, error => {
      if (!controller.signal.aborted) setCatalogError(describeError(error));
    });
    return () => controller.abort();
  }, [api, catalogAttempt, kind]);

  useEffect(() => {
    void readForm();
    return () => stateRequest.current?.abort();
  }, [readForm]);

  const watchedRun = useRef("");
  useEffect(() => {
    if (run?.state && run.state !== "running" && run.run_id !== watchedRun.current) {
      watchedRun.current = run.run_id;
      // Terminal commits may advance the conversation version or invalidate a submitted suggestion.
      void readForm();
    }
  }, [readForm, run]);

  useEffect(() => {
    setNow(Date.now());
    if (!group || !Number.isFinite(group.expiresAt) || group.expiresAt <= Date.now()) return;
    const timer = window.setTimeout(() => setNow(Date.now()), group.expiresAt - Date.now() + 10);
    return () => window.clearTimeout(timer);
  }, [group?.id, group?.expiresAt]);

  useEffect(() => () => {
    writeRequest.current?.abort();
    stopActionWatch.current?.();
  }, []);

  function update(values: Record<string, string>) {
    setDraft(previous => ({
      values: { ...previous.values, ...values },
      sources: { ...previous.sources, ...Object.fromEntries(Object.keys(values).map(key => [key, "draft" as const])) },
    }));
    setFieldError(null);
    setFormChanged(true);
  }

  const proof = snapshot?.form_context;
  const formEnabled = Boolean(proof && !formLoading && (kind === "flight" || catalog));
  const formLocked = formLoading || submitting || actionPending || busy;
  const tripId = snapshot?.trip_ref?.trip_id ?? tripRef?.trip_id;
  const tripRevision = snapshot?.trip_ref?.revision ?? tripRef?.revision;
  const currentScope = Boolean(group && snapshot && group.tripContextId === (snapshot.trip_context_id ?? 1) &&
    group.tripId === tripId && group.tripRevision === tripRevision);
  const currentGroup = Boolean(currentScope && group && now < group.expiresAt);
  const submittedSuggestionWithResult = Boolean(suggestionId && currentScope &&
    (run?.state === "completed" || run?.state === "partial") &&
    run.result?.result?.suggestion_id === suggestionId && snapshot?.suggestion_states?.[suggestionId] === "submitted");
  const visibleFormError = submittedSuggestionWithResult && formError === unavailableSuggestion ? "" : formError;
  const validation = validateQuery(kind, draft.values, catalog);
  const differsFromResult = group && Object.values(draft.sources).includes("draft") && ("field" in validation ||
    Object.entries(validation.parameters).some(([field, value]) =>
      JSON.stringify(value) !== JSON.stringify(group.parameters[field])));

  async function checkedPost(attemptKind: AttemptKind, fingerprint: string, signal: AbortSignal,
    post: (requestId: string) => Promise<QueryReceipt>) {
    const prior = attempts[attemptKind];
    const sameInput = prior?.fingerprint === fingerprint;
    const find = async (id: string) => {
      const query = new URLSearchParams({ limit: "1", client_request_id: id });
      const page = await api<Page<Run>>(path + "/runs?" + query, { signal });
      return page.items[0];
    };
    const clear = (id: string) => setAttempts(current => current[attemptKind]?.id === id
      ? { ...current, [attemptKind]: undefined } : current);

    if (prior) {
      const retained = await find(prior.id);
      if (retained) {
        clear(prior.id);
        return { receipt: retained, previousInput: !sameInput };
      }
    }
    if (signal.aborted) signal.throwIfAborted();
    const id = sameInput && prior ? prior.id : crypto.randomUUID();
    setAttempts(current => ({ ...current, [attemptKind]: { id, fingerprint } }));
    try {
      const receipt = await post(id);
      clear(id);
      return { receipt, previousInput: false };
    } catch (error) {
      if (!signal.aborted && uncertainPost(error)) {
        const retained = await find(id).catch(() => undefined);
        if (retained) {
          clear(id);
          return { receipt: retained, previousInput: false };
        }
      } else if (!signal.aborted) {
        clear(id);
      }
      throw error;
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (formLocked || !formEnabled || !proof || writeRequest.current) return;
    if ("field" in validation) {
      setFieldError(validation);
      return;
    }
    setFieldError(null);
    setFormError("");
    setActionError("");
    setSubmitting(true);
    const controller = writeRequest.current = new AbortController();
    const taskRequest = { task_type: config.type, parameters: validation.parameters };
    try {
      const fingerprint = JSON.stringify([taskRequest, tripRef]);
      const { receipt, previousInput } = await checkedPost("form", fingerprint, controller.signal,
        requestId => api<QueryReceipt>(path + "/messages", {
          method: "POST", signal: controller.signal, version: proof.version, formToken: proof.token, suggestionId,
          body: { client_request_id: requestId, entry_point: "frontend_form", task_request: taskRequest,
            ...(tripRef ? { trip_ref: tripRef } : {}) },
        }));
      if (controller.signal.aborted) return;
      setFormChanged(previousInput);
      if (previousInput) setFormError("已找回上次提交。当前表单的修改仍需确认后才能查询。");
      attach(receipt.run_id);
    } catch (error) {
      if (controller.signal.aborted) return;
      if (formConflict(error)) {
        setFormError("查询条件版本已变化，输入已保留。请核对后重新确认。");
        await readForm();
      } else {
        setFormError(describeError(error));
      }
    } finally {
      if (!controller.signal.aborted) {
        writeRequest.current = undefined;
        setSubmitting(false);
      }
    }
  }

  async function candidateAction(target: QueryTarget, action: "select" | "ask" | "requery", text: string) {
    if (!(action === "requery" ? currentScope : currentGroup) || !group || target.query_id !== group.id ||
        formLocked || writeRequest.current || !group.cards.some(row => row.id === target.candidate_id)) return;
    if (!text.trim()) return;
    setActionError("");
    setActionPending(true);
    const controller = writeRequest.current = new AbortController();
    try {
      const resultAction = { action, ...target };
      const fingerprint = JSON.stringify([resultAction, text.trim(), tripRef]);
      const { receipt, previousInput } = await checkedPost(action === "requery" ? "refresh" : "candidate", fingerprint, controller.signal, requestId => {
        if (action !== "requery" && Date.now() >= group.expiresAt) {
          return Promise.reject(new ApiError(410, "EXPIRED", "候选已过期，请重新查询。"));
        }
        return api<QueryReceipt>(path + "/messages", {
          method: "POST", signal: controller.signal,
          body: { client_request_id: requestId, entry_point: "controlled_action", result_action: resultAction,
            text: text.trim(), ...(tripRef ? { trip_ref: tripRef } : {}) },
        });
      });
      if (controller.signal.aborted) return;
      if (action === "ask" && !previousInput) {
        onOpenChat(receipt.run_id);
        return;
      }
      if (action === "requery") {
        attach(receipt.run_id);
        setActionPending(false);
        return;
      }
      if (previousInput) setActionError("已找回上次候选操作。请核对结果后重新选择。");
      stopActionWatch.current?.();
      stopActionWatch.current = watchRun(api, { ownerId: owner.id, conversationId, runId: receipt.run_id }, (_next, connection) => {
        if (connection === "unavailable") {
          setActionError("暂时无法核对选择结果，请返回聊天确认。");
          setActionPending(false);
        }
      }, next => {
        void readForm().finally(() => setActionPending(false));
        if (next.state !== "completed") setActionError(next.result?.assistant_text || stateLabels[next.state]);
      });
    } catch (error) {
      if (!controller.signal.aborted) {
        setActionPending(false);
        setActionError(describeError(error));
        if (formConflict(error)) void readForm();
      }
    } finally {
      if (!controller.signal.aborted) writeRequest.current = undefined;
    }
  }

  function ask(target: QueryTarget, title: string, request?: string) {
    if (!currentGroup || !group || Date.now() >= group.expiresAt || formLocked) return;
    const text = "关于刚才查询的" + title + "，" + (request ?? "");
    if (onAsk) onAsk(target, text);
    else setAsked({ target, text });
  }

  const selections = snapshot?.selected_query_items ?? [];
  const selected = selections.find(item => item.query_id === group?.id);

  return <section className={`query-workbench query-workbench--${kind}`} data-workbench={kind} aria-labelledby="query-workbench-title">
    <header className="query-workbench__header">
      <div><h2 id="query-workbench-title">{config.title}</h2><p>{config.note}</p></div>
      <button type="button" onClick={() => onOpenChat(runId ?? undefined)}>返回聊天</button>
    </header>
    <div className="query-workbench__body">
      {selections.length > 0 && <section className="query-answer" aria-label="已选候选">
        <h3>已选候选</h3>
        <ul>{selections.map(item => <li key={item.query_id}>
          {item.title}{item.date && <> · <time dateTime={item.date}>{item.date}</time></>}
        </li>)}</ul>
        <p>这些是你选中的查询结果，尚未预订。</p>
      </section>}
      <TaskForm api={api} kind={kind} catalog={catalog} draft={draft} suggestion={suggestion} error={fieldError}
        disabled={formLocked} enabled={formEnabled} onUpdate={update} onSubmit={submit} onFieldError={setFieldError} />
      {catalogError && <p className="query-notice" role="alert">地点目录暂不可读。{catalogError}
        {" "}<button type="button" onClick={() => setCatalogAttempt(value => value + 1)}>重试读取目录</button></p>}
      {visibleFormError && <p className="query-notice" role="alert">{visibleFormError}
        {!formEnabled && !formLoading && <button type="button" onClick={() => { setFormError(""); void readForm(); }}>
          刷新查询条件</button>}</p>}
      <div className="query-run-status" role="status">
        {submitting ? "正在提交查询…" : busy && !run ? "正在读取查询进度…" : formLoading && !run ? "正在核对查询条件…" :
          run ? stateLabels[run.state] : formEnabled ? "请核对条件后确认查询。" : ""}
        {actionPending && " 正在确认候选…"}
        {run?.state === "running" && <button type="button" disabled={cancelling} onClick={() => void cancel()}>
          {cancelling ? "正在取消…" : "取消查询"}</button>}
      </div>
      {(formChanged && group || differsFromResult) &&
        <p className="query-notice">表单条件已修改。下方仍是上次查询的结果，需再次确认才能查询新条件。</p>}
      {runError && <p className="query-notice" role="alert">{runError}</p>}
      {actionError && <p className="query-notice" role="alert">{actionError}</p>}
      {run?.result?.assistant_text && <p className="query-answer">{run.result.assistant_text}</p>}
      {group && <QueryCandidates key={group.id} group={group} kind={kind} selected={selected ?? snapshot?.selected_query_candidate}
        hotelArea={catalog?.hotel_areas.find(row => row.id === group.parameters.place_id)?.label}
        actionEnabled={currentGroup} dispatching={formLocked} onAsk={ask}
        onRefresh={currentScope && group.cards.length ? () => {
          void candidateAction({ query_id: group.id, candidate_id: group.cards[0].id }, "requery", "按原条件重新查询");
        } : undefined}
        onSelect={(target, title) => void candidateAction(target, "select", "选择" + title)} />}
      {asked && currentGroup && <form className="query-followup" onSubmit={event => {
        event.preventDefault();
        void candidateAction(asked.target, "ask", asked.text);
      }}>
        <label htmlFor="query-followup-text">在聊天中继续询问此结果</label>
        <textarea id="query-followup-text" rows={2} required maxLength={4000} value={asked.text}
          onChange={event => setAsked({ ...asked, text: event.currentTarget.value })} />
        <div className="query-actions">
          <button className="query-primary" type="submit" disabled={actionPending}>提交问题并返回聊天</button>
          <button type="button" onClick={() => setAsked(undefined)}>取消询问</button>
        </div>
      </form>}
    </div>
  </section>;
}

function ScopedQueryPage({ kind, ...props }: QueryPageProps & { kind: QueryKind }) {
  const { owner } = useSession();
  return <QueryPage key={JSON.stringify([owner.id, props.conversationId, props.tripRef?.trip_id, props.suggestion?.id])}
    kind={kind} {...props} />;
}

export const RailPage = (props: QueryPageProps) => <ScopedQueryPage kind="rail" {...props} />;
export const FlightPage = (props: QueryPageProps) => <ScopedQueryPage kind="flight" {...props} />;
export const HotelPage = (props: QueryPageProps) => <ScopedQueryPage kind="hotel" {...props} />;
