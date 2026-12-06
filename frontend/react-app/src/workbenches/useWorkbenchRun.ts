import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { describeError, segment } from "../api/client";
import { watchRun } from "../api/sse";
import type { Conditions, Page, Run } from "../api/types";
import { useSession } from "../app/AuthBoundary";
import { kindForTask } from "./navigation";
import { useWorkbenchDraft } from "./useWorkbenchDraft";

export function useWorkbenchRun(conversationId: string, kind: string, scopeKey?: string) {
  const { api, owner } = useSession();
  const [search, setSearch] = useSearchParams();
  const explicit = search.get("run") ?? undefined;
  const [pinned, setPinned] = useWorkbenchDraft<string | undefined>(conversationId, kind + ".run", undefined, scopeKey);
  const [recent, setRecent] = useState<{ scopeKey?: string; runId?: string }>();
  const [run, setRun] = useState<Run | null>(null);
  const [error, setError] = useState<string>();
  const [cancelling, setCancelling] = useState(false);
  const [cancelError, setCancelError] = useState<string>();
  const runId = explicit ?? pinned ?? (recent?.scopeKey === scopeKey ? recent?.runId : undefined);
  const attach = useCallback((id: string) => {
    setPinned(id);
    setSearch(current => {
      const next = new URLSearchParams(current);
      next.set("run", id);
      return next;
    }, { replace: true });
  }, [setPinned, setSearch]);

  useEffect(() => {
    if (explicit || pinned || (kind === "itinerary" && scopeKey?.startsWith("trip:"))) return;
    const controller = new AbortController();
    const base = "/conversations/" + segment(conversationId);
    const options = { signal: controller.signal };
    void Promise.all([api<Page<Run>>(base + "/runs?limit=100", options), api<Conditions>(base + "/state", options)])
      .then(([{ items }, state]) => {
        if (controller.signal.aborted) return;
        const scope = state.trip_context_id ?? 1;
        const match = items.find(item => {
          const result = item.result?.result;
          const itemScope = item.trip_context_id ?? item.task_snapshot?.trip_context_id ?? result?.trip_context_id;
          if (itemScope !== scope || result?.kind === "task_suggestion") return false;
          return kindForTask(item.task_snapshot?.task_type ?? result?.task_type) === kind ||
            (kind === "itinerary" && (result?.kind === "itinerary" || Boolean(result?.itinerary_draft)));
        });
        setRecent({ scopeKey, runId: match?.run_id });
      }).catch(failure => { if (!controller.signal.aborted) setError(describeError(failure)); });
    return () => controller.abort();
  }, [api, conversationId, explicit, kind, pinned, scopeKey]);

  useEffect(() => {
    if (!runId) return;
    const controller = new AbortController();
    let stop: (() => void) | undefined;
    setError(undefined);
    void api<Run>("/runs/" + segment(runId), { signal: controller.signal }).then(own => {
      if (controller.signal.aborted) return;
      if (own.conversation_id !== conversationId || own.run_id !== runId) {
        setError("当前会话无法访问这条运行记录。");
        return;
      }
      setRun(own);
      if (own.state !== "running") return;
      stop = watchRun(api, { ownerId: owner.id, conversationId, runId }, (view, connection) => {
        if (connection === "unavailable") setError("运行状态暂时无法读取，请刷新后重试。");
        else setRun({ ...own, state: view.state, result: view.result, can_regenerate: view.canRegenerate });
      }, () => {});
    }).catch(failure => { if (!controller.signal.aborted) setError(describeError(failure)); });
    return () => { controller.abort(); stop?.(); };
  }, [api, conversationId, owner.id, runId]);

  const current = run?.run_id === runId ? run : null;
  async function cancel() {
    if (!current || current.state !== "running" || cancelling) return;
    setCancelling(true);
    setCancelError(undefined);
    try { await api("/runs/" + segment(current.run_id) + "/cancel", { method: "POST" }); }
    catch (failure) { setCancelError(describeError(failure)); }
    finally { setCancelling(false); }
  }
  return { run: current, runId, busy: Boolean(runId && !error && (!current || current.state === "running")),
    error: error ?? cancelError, attach, cancel, cancelling };
}
