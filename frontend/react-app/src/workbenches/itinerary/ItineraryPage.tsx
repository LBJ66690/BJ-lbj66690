import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ApiError, describeError, segment } from "../../api/client";
import type { Conditions, Page, Run } from "../../api/types";
import { useSession } from "../../app/AuthBoundary";
import { MarkdownBody } from "../../chat/MarkdownBody";
import { useWorkbenchDraft } from "../useWorkbenchDraft";
import { useWorkbenchRun } from "../useWorkbenchRun";
import {
  activityLabel, amount, conditionLabels, evidenceFor, feasibilityLabel, fieldLabel, isProtected, lockIds, time,
  type Block, type Day, type Draft, type ExportReply, type PatchReceipt, type PatchReply, type Proposal,
  type Stop, type TripRevision,
} from "./model";
import { clearAttempt, draftSaveKey, patchOperationKey, readAttempt, retainAttempt, type Patch } from "./patchOperation";
import { DayTimeline, Details, PatchDiff } from "./TimelineView";
import "./itinerary.css";

type Props = {
  conversationId: string; chatHref: string; draftId?: string; tripId?: string; tripRevision?: number;
  onRun?: (runId: string) => void; onSaved?: () => void;
};
type Selection = { day: Day; index: number; item?: Stop | Block };
type DraftChange = {
  label: string; before: string; after: string; preserved: string[]; costBefore: string; costAfter: string;
};
type Outgoing = {
  id: string; text: string; changes?: Record<string, string | number>; version?: number; trip?: TripRevision;
  contextId?: number;
};
const noFields: Record<string, string> = {};
const completed = (packet: PatchReceipt, patch: Patch) => packet.save_status === "saved" &&
  packet.trip_id === patch.proposal.trip_id && packet.proposal_id === patch.proposal.proposal_id &&
  packet.revision === patch.proposal.base_revision + 1;
const uncertain = (error: unknown) => error instanceof ApiError && (error.status === 0 || error.status >= 500);
const draftPath = (id: string) => "/drafts/" + segment(id);
const tripPath = (id: string) => "/trips/" + segment(id);

export function ItineraryPage({ conversationId, chatHref, draftId, tripId, tripRevision, onRun, onSaved }: Props) {
  const { owner, api } = useSession();
  const [, setSearch] = useSearchParams();
  const base = "/conversations/" + segment(conversationId);
  const [conditions, setConditions] = useState<Conditions>();
  const [draft, setDraft] = useState<Draft>();
  const [trip, setTrip] = useState<TripRevision>();
  const contextId = conditions ? conditions.trip_context_id ?? 1 : undefined;
  const scopeKey = tripId ? `trip:${tripId}:${trip?.revision ?? tripRevision ?? ""}`
    : contextId !== undefined ? "context:" + contextId : undefined;
  const { run, runId, busy: running, error: runError, attach, cancel, cancelling } = useWorkbenchRun(conversationId, "itinerary", scopeKey);
  const [form, setForm] = useWorkbenchDraft(JSON.stringify([owner.id, conversationId]), "itinerary", noFields, scopeKey);
  const patchStorageKey = patchOperationKey(owner.id, conversationId, tripId);
  const [selection, setSelection] = useState<Selection>();
  const [dayIndex, setDayIndex] = useState(0);
  const [pending, setPending] = useState(false);
  const [loading, setLoading] = useState(Boolean(tripId || draftId));
  const [checked, setChecked] = useState(false);
  const [issue, setIssue] = useState("");
  const [message, setMessage] = useState("");
  const [patch, setPatch] = useState(() => readAttempt(patchStorageKey, tripId, conversationId));
  const [draftChange, setDraftChange] = useState<DraftChange>();
  const [exported, setExported] = useState<ExportReply>();
  const [retryRun, setRetryRun] = useState<Outgoing>();
  const [retrySave, setRetrySave] = useState(false);
  const [, markProposalExpiry] = useState(0);
  const [refresh, refreshResource] = useState(0);
  const [draftRefresh, refreshConditions] = useState(0);
  const operation = useRef(false);
  const restoredLookup = useRef(false);
  const active = useRef(false);
  const seenRun = useRef<string>(undefined);
  const rejectedProposals = useRef(new Set<string>());
  const scope = useRef("");
  scope.current = JSON.stringify([owner.id, conversationId, tripId ?? contextId]);

  function routeResource(value: { draft?: string; trip?: string; revision?: number }) {
    setSearch(current => {
      const next = new URLSearchParams(current);
      next.delete("run");
      for (const key of ["draft", "trip", "revision"] as const) {
        if (value[key] === undefined) next.delete(key);
        else next.set(key, String(value[key]));
      }
      return next;
    }, { replace: true });
  }

  useEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void api<Conditions>(base + "/state", { signal: controller.signal })
      .then(value => { if (!controller.signal.aborted) setConditions(value); })
      .catch(error => { if (!controller.signal.aborted) setIssue(describeError(error)); });
    return () => controller.abort();
  }, [api, base, draftRefresh, run?.state]);

  useEffect(() => {
    const controller = new AbortController();
    if (tripId) {
      setDraft(undefined);
      setLoading(true);
      void api<TripRevision>(tripPath(tripId), { signal: controller.signal })
        .then(value => {
          if (controller.signal.aborted) return;
          if (value.trip_id !== tripId) throw Error("保存记录不匹配");
          setTrip(value);
          setExported(undefined);
          if (tripRevision && value.revision !== tripRevision) {
            setMessage(`已读取当前版本 r${value.revision}，请以当前版本为准。`);
            setSearch(current => {
              const next = new URLSearchParams(current);
              next.set("revision", String(value.revision));
              return next;
            }, { replace: true });
          }
        }).catch(error => {
          if (!controller.signal.aborted) {
            setTrip(undefined);
            setIssue(describeError(error));
          }
        }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    } else if (draftId) {
      setTrip(undefined);
      setLoading(true);
      void api<Draft>(draftPath(draftId), { signal: controller.signal })
        .then(value => {
          if (controller.signal.aborted) return;
          if (value.draft_id !== draftId) throw Error("草稿记录不匹配");
          setDraft(value);
          setChecked(false);
        }).catch(error => {
          if (!controller.signal.aborted) {
            setDraft(undefined);
            setIssue(describeError(error));
          }
        }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    } else {
      setTrip(undefined);
      setDraft(undefined);
      setLoading(false);
    }
    return () => controller.abort();
  }, [api, tripId, draftId, refresh]);

  useEffect(() => {
    if (!run || run.state === "running" || seenRun.current === run.run_id || runError) return;
    const result = run.result?.result;
    if (!result) return;
    if (result.kind === "patch_preview") {
      if (!trip || loading) return;
      seenRun.current = run.run_id;
      const proposal = result as unknown as Proposal;
      if (proposal.trip_id === trip.trip_id && proposal.base_revision === trip.revision &&
          typeof proposal.proposal_id === "string" && !rejectedProposals.current.has(proposal.proposal_id)) {
        setPatch(current => current?.pending ? current : { proposal, key: crypto.randomUUID(), conversationId });
      }
    } else if (!tripId) {
      seenRun.current = run.run_id;
      const candidate = result.kind === "itinerary" ? result : result.itinerary_draft as typeof result;
      if (typeof candidate?.draft_id === "string" && candidate.draft_id !== draftId) {
        setDraftChange(undefined);
        setSelection(undefined);
        setDayIndex(0);
        routeResource({ draft: candidate.draft_id });
      }
    }
  }, [run, runError, trip, loading, tripId, draftId, conversationId]);

  useEffect(() => {
    if (!patch?.proposal.expires_at) return;
    const delay = Date.parse(patch.proposal.expires_at) - Date.now();
    if (!Number.isFinite(delay) || delay <= 0) return;
    const timer = window.setTimeout(() => markProposalExpiry(value => value + 1), delay + 15);
    return () => window.clearTimeout(timer);
  }, [patch?.proposal.expires_at]);

  useEffect(() => {
    if (!patch?.restored || restoredLookup.current || loading || running || !trip) return;
    restoredLookup.current = true;
    applyPatch("check");
  }, [patch, trip, loading, running]);

  const resource = tripId ? (trip?.trip_id === tripId ? trip : undefined) :
    (draft?.draft_id === draftId ? draft : undefined);
  const timeline = resource?.timeline?.result;
  const day = timeline?.days?.[dayIndex] ?? timeline?.days?.[0];
  const locks = resource && timeline ? lockIds(resource, timeline) : new Set<string>();
  const disabled = pending || loading || running;

  async function during(action: (stillHere: () => boolean) => Promise<void>) {
    if (operation.current) return;
    operation.current = true;
    setPending(true);
    setIssue("");
    setMessage("");
    const initial = scope.current;
    const stillHere = () => active.current && initial === scope.current;
    try { await action(stillHere); }
    catch (error) { if (stillHere()) setIssue(describeError(error)); }
    finally {
      operation.current = false;
      if (active.current) setPending(false);
    }
  }

  async function send(request: Outgoing) {
    await during(async stillHere => {
      let version = request.version;
      try {
        if (request.contextId !== undefined) {
          const snapshot = await api<Conditions>(base + "/state");
          if (!stillHere()) return;
          if (request.contextId !== (snapshot.trip_context_id ?? 1)) {
            setRetryRun(undefined);
            setConditions(snapshot);
            setIssue("当前旅行已切换，请核对新旅行的条件后再提交。");
            return;
          }
          version ??= snapshot.version;
        }
        if (!stillHere()) return;
        const sent = await api<Pick<Run, "run_id">>(base + "/messages", {
          method: "POST", version,
          body: { client_request_id: request.id, text: request.text, entry_point: "chat",
            ...(request.changes ? { form_patch: { form_version: version, changes: request.changes } } : {}),
            ...(request.trip ? { trip_ref: { trip_id: request.trip.trip_id, revision: request.trip.revision } } : {}),
          },
        });
        if (stillHere()) attachRun(sent.run_id);
      } catch (error) {
        if (uncertain(error)) {
          const found = await api<Page<Run>>(base + "/runs?limit=1&client_request_id=" + segment(request.id))
            .catch(() => null);
          if (!stillHere()) return;
          if (found?.items[0]?.run_id) { attachRun(found.items[0].run_id); return; }
          setRetryRun({ ...request, version });
        }
        if (stillHere() && error instanceof ApiError && error.status === 409) {
          setRetryRun(undefined);
          refreshConditions(value => value + 1);
        }
        throw error;
      }
    });
  }

  function attachRun(id: string) {
    setRetryRun(undefined);
    attach(id);
    onRun?.(id);
  }

  function askPlanner(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (disabled || retryRun || patch || contextId === undefined) return;
    const changes = Object.fromEntries(Object.entries(form).filter(([key, value]) => key !== "note" && value.trim())
      .map(([key, value]) => [key, ["days", "adults", "children"].includes(key) ? Number(value) : value.trim()]));
    const confirmed = Object.entries(changes).map(([key, value]) => `${fieldLabel(key)}：${value}`).join("，");
    const details = [confirmed, form.note?.trim()].filter(Boolean).join("。");
    const text = `请帮我规划这趟旅行的行程${details ? "。" + details : ""}。`;
    setDraftChange(undefined);
    void send({ id: crypto.randomUUID(), text, contextId, changes: Object.keys(changes).length ? changes : undefined });
  }

  function askEdit(event: FormEvent<HTMLFormElement>, target: Selection) {
    event.preventDefault();
    if (!trip || disabled || patch || retryRun) return;
    const data = new FormData(event.currentTarget);
    const instruction = String(data.get("instruction") ?? "").trim();
    if (!instruction) return;
    const selected = target.item;
    const label = selected ? "stop_id" in selected ? selected.label : (selected.kind === "rest" ? "休息" : "用餐") : "";
    const id = selected ? "stop_id" in selected ? selected.stop_id : selected.block_id : target.day.day_id;
    const limit = `第${target.index + 1}天${target.day.date ? " " + target.day.date : ""}${label ? "的" + label : ""}`;
    void send({ id: crypto.randomUUID(), trip, text:
      `只调整${limit}${id ? "（目标编号 " + id + "）" : ""}：${instruction}。其他日期和安排保持不变。请先预览修改。` });
  }

  function editStop(event: FormEvent<HTMLFormElement>, target: Selection & { item: Stop }) {
    event.preventDefault();
    if (disabled || patch || !timeline || isProtected(target.item, locks) || !target.day.date) return;
    const input = new FormData(event.currentTarget);
    const arrival = String(input.get("arrival") ?? "");
    const departure = String(input.get("departure") ?? "");
    if (departure <= arrival) { setIssue("离开时间须晚于到达时间。"); return; }
    const edit = { stop_id: target.item.stop_id, arrival, departure };
    void during(async stillHere => {
      if (trip) {
        const reply = await api<PatchReply>(tripPath(trip.trip_id) + "/patch/preview", {
          method: "POST", body: { ...edit, date: target.day.date, base_revision: trip.revision },
        });
        if (!stillHere()) return;
        if (reply.result.kind !== "patch_preview") {
          setIssue(reply.result.action ?? "当前安排暂时无法修改。");
          return;
        }
        if (reply.result.trip_id !== trip.trip_id || reply.result.base_revision !== trip.revision) {
          setIssue("修改预览与当前行程版本不一致，请刷新。");
          return;
        }
        setPatch({ proposal: reply.result, key: crypto.randomUUID() });
        setSelection(undefined);
      } else if (draft) {
        const value = await api<Draft>(draftPath(draft.draft_id) + "/edit", { method: "POST", body: edit });
        if (!stillHere()) return;
        const next = value.timeline?.result;
        const updated = next?.days?.flatMap(row => row.stops).find(stop => stop.stop_id === target.item.stop_id);
        if (!next || !updated || !value.draft_id) { setIssue("修改后的草稿缺少可校验的时间轴。"); return; }
        setDraftChange({
          label: target.item.label,
          before: [time(target.item.arrival_local || target.item.suggested_start_local),
            time(target.item.departure_local || target.item.suggested_end_local)].join("–"),
          after: [time(updated.arrival_local || updated.suggested_start_local),
            time(updated.departure_local || updated.suggested_end_local)].join("–"),
          preserved: [...locks].map(id => activityLabel(next, id)).filter((label): label is string => Boolean(label)),
          costBefore: amount(timeline.budget?.total_fen, timeline.budget?.currency),
          costAfter: amount(next.budget?.total_fen, next.budget?.currency),
        });
        setDraft(value);
        setChecked(false);
        setSelection(undefined);
        routeResource({ draft: value.draft_id });
        setMessage("草稿已重新校验，请核对修改后再确认保存。");
      }
    });
  }

  function saveDraft() {
    if (disabled || !draft || !draft.confirmation_token || !checked || !timeline ||
        timeline.feasibility === "conflict" || draft.next_question) return;
    void during(async stillHere => {
      const current = await api<Draft>(draftPath(draft.draft_id));
      if (!stillHere()) return;
      if (current.draft_version !== draft.draft_version || !current.confirmation_token ||
          current.confirmation_token !== draft.confirmation_token || current.timeline?.result.feasibility === "conflict") {
        setDraft(current);
        setChecked(false);
        setRetrySave(false);
        setIssue("草稿已变化，请重新核对并确认。");
        return;
      }
      const storageKey = draftSaveKey(owner.id, draft.draft_id);
      let key = sessionStorage.getItem(storageKey);
      if (!key) { key = crypto.randomUUID(); sessionStorage.setItem(storageKey, key); }
      try {
        const saved = await api<TripRevision>("/trips", { method: "POST", body: {
          confirmed: true, draft_id: current.draft_id, draft_version: current.draft_version,
          confirmation_token: current.confirmation_token, accepted_unknowns: current.unknowns ?? [],
          idempotency_key: key,
        } });
        if (!stillHere()) return;
        if (!saved.trip_id || !saved.revision) { setRetrySave(true); return; }
        onSaved?.();
        const authoritative = await api<TripRevision>(tripPath(saved.trip_id));
        if (!stillHere()) return;
        if (authoritative.trip_id !== saved.trip_id || authoritative.revision < saved.revision) {
          setRetrySave(true);
          setIssue("保存回执与读取的版本暂未对齐，可以重试本次保存。");
          return;
        }
        setRetrySave(false);
        setChecked(false);
        setDraftChange(undefined);
        setTrip(authoritative);
        setMessage(`行程已保存为 r${saved.revision}。`);
        routeResource({ trip: authoritative.trip_id, revision: authoritative.revision });
      } catch (error) {
        if (stillHere() && uncertain(error)) {
          setRetrySave(true);
          setIssue("保存状态待确认。重试会提交同一份草稿确认，并沿用原确认编号。");
          return;
        }
        throw error;
      }
    });
  }

  function applyPatch(action: "commit" | "discard" | "check") {
    if (!patch || !trip || disabled || patch.proposal.trip_id !== trip.trip_id) return;
    if (action !== "check" && trip.revision !== patch.proposal.base_revision) return;
    const { proposal, key } = patch;
    const url = tripPath(trip.trip_id) + "/patch/";
    const stale = Boolean(proposal.expires_at && Date.parse(proposal.expires_at) <= Date.now());
    if (action === "commit" && (stale || (patch.pending && !patch.canRetry) || (!patch.restored &&
        (proposal.rule_status === "conflict" || proposal.save_status !== "awaiting_confirmation" ||
        proposal.needs_user_choice !== true)))) return;
    void during(async stillHere => {
      try {
        if (action === "commit") retainAttempt(patchStorageKey, patch);
        const receipt = await api<PatchReceipt>(url + (action === "check" ? "operations/" + segment(key) : action),
          action === "check" ? undefined : { method: "POST", body: {
            proposal_id: proposal.proposal_id, base_revision: proposal.base_revision,
            ...(patch.conversationId ? { conversation_id: patch.conversationId } : {}),
            ...(action === "commit" ? { confirmed: true, idempotency_key: key } : {}),
          } });
        if (!stillHere()) return;
        if (action === "discard" && receipt.save_status === "discarded" && receipt.trip_id === trip.trip_id) {
          rejectedProposals.current.add(proposal.proposal_id);
          clearAttempt(patchStorageKey, key);
          setPatch(undefined);
          setMessage("已保留原行程。");
          routeResource({ trip: trip.trip_id, revision: trip.revision });
          return;
        }
        if (completed(receipt, patch)) {
          onSaved?.();
          const value = await api<TripRevision>(tripPath(trip.trip_id));
          if (!stillHere()) return;
          if (value.trip_id === trip.trip_id && value.revision >= (receipt.revision ?? Infinity)) {
            rejectedProposals.current.add(proposal.proposal_id);
            clearAttempt(patchStorageKey, key);
            setPatch(undefined);
            setTrip(value);
            setExported(undefined);
            setMessage(`修改已保存为 r${receipt.revision}。`);
            routeResource({ trip: value.trip_id, revision: value.revision });
            return;
          }
        }
        if (action === "check" && receipt.save_status === "unknown_commit") {
          if (stale || trip.revision !== proposal.base_revision) {
            clearAttempt(patchStorageKey, key);
            setPatch(undefined);
            routeResource({ trip: trip.trip_id, revision: trip.revision });
            setIssue("服务器尚无本次保存回执，原预览已失效。");
            return;
          }
          setPatch({ ...patch, pending: true, canRetry: true });
          setMessage("服务器尚无本次保存回执，可以用原确认编号重试。");
          return;
        }
        setPatch({ ...patch, pending: true, canRetry: false });
        setMessage("保存状态待确认，请查询本次操作。");
      } catch (error) {
        if (!stillHere()) return;
        if (error instanceof ApiError && [409, 410].includes(error.status)) {
          rejectedProposals.current.add(proposal.proposal_id);
          clearAttempt(patchStorageKey, key);
          setPatch(undefined);
          refreshResource(value => value + 1);
          routeResource({ trip: trip.trip_id, revision: trip.revision });
        } else if (action === "commit" || action === "check") {
          if (uncertain(error)) {
            setPatch({ ...patch, pending: true, canRetry: false });
            setIssue("保存状态待确认，请查询本次操作。");
            return;
          }
        }
        throw error;
      }
    });
  }

  function exportTrip(format: "html" | "pdf") {
    if (!trip || disabled || patch?.pending) return;
    void during(async stillHere => {
      const packet = await api<ExportReply>(tripPath(trip.trip_id) + "/exports", {
        method: "POST", body: { revision: trip.revision, format },
      });
      if (!stillHere()) return;
      if (packet.result.revision !== trip.revision || !/^[a-f0-9]{32}$/i.test(packet.result.artifact_id ?? "")) {
        setIssue("导出的版本与已读取的行程不一致。");
        return;
      }
      setExported(packet);
      setMessage(packet.result.status === "fallback_available" ? "PDF 生成失败，已提供同版本 HTML。" : `已生成 r${trip.revision} 路书。`);
    });
  }

  const activePatch = patch && trip?.trip_id === patch.proposal.trip_id &&
    (patch.pending || trip.revision === patch.proposal.base_revision) ? patch : undefined;
  const patchExpired = Boolean(activePatch?.proposal.expires_at && Date.parse(activePatch.proposal.expires_at) <= Date.now());
  const exportHref = exported && exported.result.revision === trip?.revision
    ? "/api/v2/exports/" + exported.result.artifact_id : undefined;
  const draftCanSave = !tripId && !loading && draft?.draft_id === draftId && draft?.confirmation_token &&
    timeline?.kind === "itinerary" && timeline.feasibility !== "conflict" && !draft.next_question;
  const runText = run?.state === "running" ? "" : run?.result?.assistant_text;

  return <section className="itinerary-workbench" aria-labelledby="itinerary-heading">
    <header className="itinerary-heading">
      <div><h1 id="itinerary-heading">行程规划</h1>
        {trip && <p>{String(trip.title ?? trip.fields?.destination ?? "已保存行程")} · 已保存 r{trip.revision}</p>}
        {!trip && draft && <p>行程草稿 · {feasibilityLabel(timeline?.feasibility)}</p>}
      </div>
      <div className="itinerary-actions">
        {(tripId || draftId) && <button type="button" disabled={disabled || activePatch?.pending || retrySave}
          onClick={() => { setIssue(""); setChecked(false); refreshResource(value => value + 1); }}>刷新行程</button>}
        <Link to={chatHref}>返回聊天</Link>
      </div>
    </header>

    {!tripId && <details className="itinerary-section" open={!draftId}>
      <summary>填写旅行条件（选填）</summary>
      <form onSubmit={askPlanner} className="itinerary-condition-form">
        <div className="itinerary-conditions">
          {Object.entries(conditionLabels).map(([name, label]) => {
            const slot = conditions?.slots?.[name];
            return <label key={name}>{label}
              {name === "pace" ? <select name={name} disabled={!conditions} value={form[name] ?? ""} onChange={event =>
                setForm(previous => ({ ...previous, [name]: event.target.value }))}>
                <option value="">未填写</option><option>常规节奏</option><option>慢节奏</option>
              </select> : <input name={name} maxLength={120} disabled={!conditions}
                type={name === "start_date" ? "date" : ["days", "adults", "children"].includes(name) ? "number" : "text"}
                min={name === "days" || name === "adults" ? 1 : name === "children" ? 0 : undefined}
                max={name === "days" ? 7 : name === "adults" || name === "children" ? 30 : undefined}
                value={form[name] ?? ""} onChange={event => setForm(previous => ({ ...previous, [name]: event.target.value }))} />}
              {slot && (typeof slot.value === "string" || typeof slot.value === "number") &&
                <small>当前会话 · {slot.value} · {slot.confirmed_input ? "已确认" : "待核对"}</small>}
            </label>;
          })}
        </div>
        <label>其他安排<textarea name="note" maxLength={1600} value={form.note ?? ""} disabled={!conditions}
          onChange={event => setForm(previous => ({ ...previous, note: event.target.value }))}
          placeholder="例如：午饭后留一小时休息，同一区域连住" /></label>
        <div className="itinerary-actions">
          <button type="submit" className="itinerary-primary" disabled={disabled || !conditions || Boolean(retryRun) || retrySave}>请 Agent 规划</button>
          {retryRun && <button type="button" disabled={disabled} onClick={() => { void send(retryRun); }}>查询并重试本次规划</button>}
        </div>
      </form>
    </details>}

    {issue && <p role="alert" className="itinerary-alert">{issue}</p>}
    {runError && <p role="alert" className="itinerary-alert">{runError}</p>}
    {message && <p role="status">{message}</p>}
    {loading && <p role="status">正在读取行程…</p>}
    {running && <p role="status">Agent 正在处理行程。也可<Link to={chatHref}>在聊天查看进度</Link>。</p>}
    {run?.state === "running" && !run.task_snapshot && <button type="button" disabled={cancelling}
      onClick={() => { void cancel(); }}>停止行程任务</button>}
    {run?.state === "cancelled" && <p role="status">行程任务已取消。</p>}
    {runText && runId && !running && <details className="itinerary-section" open={!timeline}>
      <summary>Agent 的行程说明</summary><MarkdownBody text={runText} />
    </details>}
    {draft?.next_question && <p>{draft.next_question}</p>}
    {resource && !loading && !timeline && <p>此记录暂时没有可展示的时间轴。</p>}

    {timeline && day && <div className="itinerary-layout">
      <nav aria-label="行程日期" className="itinerary-days">
        {timeline.days.map((item, index) => <button type="button" key={item.day_id ?? item.date ?? index}
          aria-pressed={day === item} onClick={() => { setDayIndex(index); setSelection(undefined); }}>
          <span>第 {index + 1} 天</span>{item.date && <small>{item.date}</small>}
        </button>)}
      </nav>
      <section className="itinerary-section itinerary-day" aria-labelledby="itinerary-day-heading">
        <h2 id="itinerary-day-heading">{day.date ?? `第 ${dayIndex + 1} 天`}</h2>
        {timeline.data_mode === "fixture" && <p className="itinerary-detail">离线资料 · 出行信息待核实</p>}
        <DayTimeline day={day} timeline={timeline} last={day === timeline.days.at(-1)} lockedIds={locks}
          actions={item => {
            if (item && isProtected(item, locks)) return null;
            if (day.day_id && locks.has(day.day_id) || day.date && locks.has("day:" + day.date)) return null;
            if (!trip && (!item || !("stop_id" in item) || !(item.arrival_local || item.suggested_start_local))) return null;
            if (!day.date) return null;
            const label = !item ? "修改当天安排" : "stop_id" in item ? `修改 ${item.label}` :
              `修改${item.kind === "rest" ? "休息" : "用餐"}安排`;
            return <button type="button" disabled={disabled || Boolean(activePatch) || retrySave || Boolean(retryRun)}
              onClick={() => setSelection({ day, index: dayIndex, item })}>{label}</button>;
          }} />
      </section>
      <aside className="itinerary-details" aria-label="行程详情">
        <Details timeline={timeline} evidence={evidenceFor(timeline, resource?.timeline?.evidence ?? [])} />
      </aside>
    </div>}

    {selection && !activePatch && <section className="itinerary-section" aria-label="行程局部修改">
      <h2>局部修改 · {selection.day.date}
        {selection.item && ("label" in selection.item ? " · " + selection.item.label :
          selection.item.kind === "rest" ? " · 休息" : " · 用餐")}</h2>
      {selection.item && "stop_id" in selection.item && (selection.item.arrival_local || selection.item.suggested_start_local) &&
        <form onSubmit={event => editStop(event, { ...selection, item: selection.item as Stop })}
          key={selection.item.stop_id} className="itinerary-actions">
          <label>到达时间<input name="arrival" type="time" required
            defaultValue={time(selection.item.arrival_local || selection.item.suggested_start_local)} /></label>
          <label>离开时间<input name="departure" type="time" required
            defaultValue={time(selection.item.departure_local || selection.item.suggested_end_local)} /></label>
          <button type="submit" disabled={disabled}>预览时间修改</button>
        </form>}
      {trip && <form key={selection.item && ("stop_id" in selection.item ? selection.item.stop_id : selection.item.block_id)
        || selection.day.day_id || selection.day.date} onSubmit={event => askEdit(event, selection)} className="itinerary-edit">
        <label>想调整什么<textarea name="instruction" required maxLength={1500}
          placeholder="例如：午休改为 13:00 到 14:00" /></label>
        <button type="submit" disabled={disabled || Boolean(retryRun)}>请 Agent 预览这处修改</button>
        {retryRun && <button type="button" disabled={disabled} onClick={() => { void send(retryRun); }}>查询并重试本次修改</button>}
      </form>}
      <button type="button" disabled={disabled} onClick={() => setSelection(undefined)}>关闭修改表单</button>
    </section>}
    {draftChange && !tripId && <section className="itinerary-section">
      <h2>草稿修改预览</h2>
      <p>{draftChange.label} · {draftChange.before} → {draftChange.after}</p>
      <p>费用合计 · {draftChange.costBefore} → {draftChange.costAfter}</p>
      {draftChange.preserved.length > 0 && <p>保留安排 · {draftChange.preserved.join("、")}</p>}
    </section>}
    {draftCanSave && <section className="itinerary-section" aria-label="确认保存行程">
      <h2>确认保存新行程</h2>
      {Boolean(draft.unknowns?.length) && <ul>{draft.unknowns?.map((item, index) => <li key={index}>{item}</li>)}</ul>}
      <label className="itinerary-check"><input type="checkbox" checked={checked} disabled={disabled || retrySave}
        onChange={event => setChecked(event.target.checked)} />
        {draft.unknowns?.length ? "我已查看并接受以上待核实事项" : "我已核对这份草稿，确认保存"}</label>
      <button type="button" className="itinerary-primary" disabled={disabled || !checked} onClick={saveDraft}>
        {retrySave ? "重试本次保存" : "确认并保存行程"}</button>
    </section>}
    {timeline && activePatch && <section className="itinerary-section" aria-label="确认局部修改">
      {activePatch.restored ? <h3>继续核对上一次局部修改</h3> : <PatchDiff timeline={timeline} proposal={activePatch.proposal} />}
      {patchExpired && <p>预览已过期，请刷新后重新修改。</p>}
      <div className="itinerary-actions">
        {activePatch.pending && <button type="button" disabled={disabled} onClick={() => applyPatch("check")}>查询本次保存状态</button>}
        {(!activePatch.pending || activePatch.canRetry) && <button type="button" className="itinerary-primary"
          disabled={disabled || patchExpired || (!activePatch.restored && (activePatch.proposal.rule_status === "conflict" ||
            activePatch.proposal.save_status !== "awaiting_confirmation" || activePatch.proposal.needs_user_choice !== true))}
          onClick={() => applyPatch("commit")}>{activePatch.pending ? "重试本次确认" : "确认修改并保存"}</button>}
        {!activePatch.pending && <button type="button" disabled={disabled} onClick={() => {
          if (!patchExpired) { applyPatch("discard"); return; }
          setPatch(undefined);
          if (trip) routeResource({ trip: trip.trip_id, revision: trip.revision });
        }}>保留原行程</button>}
      </div>
    </section>}
    {trip && timeline && !loading && <section className="itinerary-section" aria-label="导出行程">
      <h2>导出 r{trip.revision} 路书</h2>
      <div className="itinerary-actions">
        <button type="button" disabled={disabled || activePatch?.pending} onClick={() => exportTrip("html")}>导出 HTML</button>
        <button type="button" disabled={disabled || activePatch?.pending} onClick={() => exportTrip("pdf")}>导出 PDF</button>
        {exportHref && <><a href={exportHref} target="_blank" rel="noopener noreferrer">预览路书 r{trip.revision}</a>
          <a href={exportHref + "?download=1"} download>下载路书 r{trip.revision}</a></>}
      </div>
    </section>}
  </section>;
}
