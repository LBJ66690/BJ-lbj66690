import { lazy, Suspense, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { describeError, segment } from "../api/client";
import type { Conditions, Run, TripRef } from "../api/types";
import { useSession } from "../app/AuthBoundary";
import { chatPath, kindForTask, record, suggestions, workbenchTitles, type ResultTarget, type WorkbenchKind } from "./navigation";
type Suggestion = { id: string; values: Record<string, unknown>; provenance?: Record<string, unknown> };
const ItineraryPage = lazy(() => import("./itinerary/ItineraryPage").then(page => ({ default: page.ItineraryPage })));
const MapPage = lazy(() => import("./map/MapPage").then(page => ({ default: page.MapPage })));
const queryPages = {
  rail: lazy(() => import("./query/QueryPages").then(page => ({ default: page.RailPage }))),
  flight: lazy(() => import("./query/QueryPages").then(page => ({ default: page.FlightPage }))),
  hotel: lazy(() => import("./query/QueryPages").then(page => ({ default: page.HotelPage }))),
};
type Props = {
  kind: WorkbenchKind;
  conversationId: string;
  onOpenChat: (runId?: string) => void;
  onUseInChat: (text: string, target?: ResultTarget) => void;
  onSaved: () => void;
};

export function Workbench(props: Props) {
  return <Suspense fallback={<p role="status">正在打开工作台…</p>}><WorkbenchBody {...props} /></Suspense>;
}

function WorkbenchBody({ kind, conversationId, onOpenChat, onUseInChat, onSaved }: Props) {
  const { api } = useSession();
  const [query] = useSearchParams();
  const runId = query.get("run") ?? undefined;
  const sourceRun = query.get("source") ?? runId;
  const suggestionId = query.get("suggestion") ?? undefined;
  const tripId = query.get("trip") ?? undefined;
  const revisionValue = Number(query.get("revision"));
  const tripRevision = Number.isSafeInteger(revisionValue) && revisionValue > 0 ? revisionValue : undefined;
  const draftId = query.get("draft") ?? undefined;
  const tripRef: TripRef | null = tripId && tripRevision ? { trip_id: tripId, revision: tripRevision } : null;
  const path = chatPath(conversationId);
  const [suggestion, setSuggestion] = useState<Suggestion>();
  const [suggestionError, setSuggestionError] = useState<string>();
  const [checked, setChecked] = useState(!suggestionId);

  useEffect(() => {
    if (!suggestionId || !sourceRun || kind === "map" || kind === "itinerary") return;
    const controller = new AbortController();
    const opts = { signal: controller.signal };
    void Promise.all([
      api<Run>("/runs/" + segment(sourceRun), opts),
      api<Conditions>("/conversations/" + segment(conversationId) + "/state", opts),
    ]).then(([run, state]) => {
      if (controller.signal.aborted) return;
      const entry = run.conversation_id === conversationId ?
        suggestions(run.result?.result).find(item => item.suggestion_id === suggestionId &&
          kindForTask(item.task_type) === kind && item.trip_context_id === (state.trip_context_id ?? 1)) : undefined;
      const status = state.suggestion_states?.[suggestionId];
      if (entry && (status === "ready" || status === "submitted")) {
        setSuggestionError("");
        setSuggestion({
          id: suggestionId, values: record(entry.prefill) ?? record(entry.values) ?? {},
          provenance: record(entry.field_provenance) ?? record(entry.provenance),
        });
      } else {
        setSuggestion(undefined);
        setSuggestionError("这条查询建议已失效。你可以重新填写条件。");
      }
      setChecked(true);
    }).catch(error => {
      if (controller.signal.aborted) return;
      setSuggestionError(describeError(error));
      setChecked(true);
    });
    return () => controller.abort();
  }, [api, conversationId, kind, sourceRun, suggestionId]);

  if (kind === "map") return <MapPage conversationId={conversationId} returnHref={path}
    onUseInChat={onUseInChat} suggestionId={suggestionId} suggestionRunId={sourceRun}
    mapSearchRunId={query.get("places") ?? undefined}
    trip={tripRef ?? undefined} />;
  if (kind === "itinerary") return <ItineraryPage conversationId={conversationId} chatHref={path}
    draftId={draftId} tripId={tripId} tripRevision={tripRevision} onSaved={onSaved} />;
  const Page = queryPages[kind];
  return <div className="workbench-space">
    {suggestionError && <p role="alert">{suggestionError}</p>}
    {checked || !sourceRun ? <Page conversationId={conversationId} onOpenChat={onOpenChat} tripRef={tripRef}
      suggestion={suggestion} onAsk={(target, text) => onUseInChat(text ?? "关于刚才选择的结果，", target)} />
      : <><Link to={path}>返回聊天</Link><p role="status">正在核对聊天建议…</p></>}
  </div>;
}

export function WorkbenchWelcome({ kind, onCreate, creating }: {
  kind: WorkbenchKind; onCreate: () => void; creating: boolean;
}) {
  return <section className="workbench-intro">
    <h1>{workbenchTitles[kind]}</h1>
    <p>选择一个会话，或新建会话来保留这次查询和后续讨论。</p>
    <button type="button" className="primary-button" disabled={creating} onClick={onCreate}>新建会话并打开</button>
    <Link to="/">返回聊天</Link>
  </section>;
}
