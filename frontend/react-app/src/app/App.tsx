import { Navigate, Route, Routes, useLocation, useMatch, useNavigate } from "react-router-dom";
import { useCallback, useEffect, useRef, useState } from "react";
import { describeError, segment } from "../api/client";
import type { Conversation as ConversationInfo, Page, Trip, TripRef } from "../api/types";
import { Shell, type SidebarProps } from "../layout/Shell";
import { mergePage } from "../state/timeline";
import { AuthBoundary, useSession } from "./AuthBoundary";
import { Conversation } from "./Conversation";
import { Workbench, WorkbenchWelcome } from "../workbenches/Workbench";
import { chatPath, isWorkbenchKind, workbenchPath, workbenchTitles, type ResultTarget } from "../workbenches/navigation";
import { WorkbenchDrafts } from "../workbenches/useWorkbenchDraft";

type Theme = SidebarProps["theme"];
const DEFAULT_THEMES = new Set(["system", "light", "dark"]);
const trimTitle = (text?: string) => text?.trim().replace(/\s+/g, " ").slice(0, 32) || "新会话";

export function App() {
  return <AuthBoundary><Routes>
    <Route path="/" element={<Workspace />}>
      <Route index element={null} />
      <Route path="c/:conversationId" element={null} />
      <Route path="workbench/:kind" element={null} />
      <Route path="c/:conversationId/workbench/:kind" element={null} />
    </Route>
    <Route path="*" element={<Navigate replace to="/" />} />
  </Routes></AuthBoundary>;
}

function Workspace() {
  const { owner, api, logout } = useSession();
  const navigate = useNavigate();
  const location = useLocation();
  const workbenchMatch = useMatch("/c/:conversationId/workbench/:kind");
  const emptyWorkbenchMatch = useMatch("/workbench/:kind");
  const chatMatch = useMatch("/c/:conversationId");
  const conversationId = (workbenchMatch ?? chatMatch)?.params.conversationId;
  const candidate = (workbenchMatch ?? emptyWorkbenchMatch)?.params.kind;
  const kind = isWorkbenchKind(candidate) ? candidate : undefined;
  const [conversations, setConversations] = useState<ConversationInfo[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [more, setMore] = useState(false);
  const [trips, setTrips] = useState<Trip[]>([]);
  const [trip, setTrip] = useState<Trip | null>(null);
  const [pendingPlan, setPendingPlan] = useState<{ conversationId: string; draftId: string }>();
  const [binding, setBinding] = useState<TripRef | null>(null);
  const [failure, setFailure] = useState<string>();
  const [theme, setTheme] = useState<Theme>(() => {
    const current = localStorage.getItem("travel.react.theme") ?? "system";
    return DEFAULT_THEMES.has(current) ? current as Theme : "system";
  });
  const [creating, setCreating] = useState(false);
  const creatingRef = useRef(false);
  const drafts = useRef(new Map<string, string>());
  const [resultTargets, setResultTargets] = useState(new Map<string, { target: ResultTarget; prefix: string }>());
  const workbenchDrafts = useRef(new Map<string, unknown>());
  const scrollPositions = useRef(new Map<string, number>());
  const [draft, setDraft] = useState("");
  const selection = useRef(0);
  const first = useRef(true);
  const navigateRef = useRef(navigate);
  navigateRef.current = navigate;
  const cidRef = useRef(conversationId);
  cidRef.current = conversationId;

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("travel.react.theme", theme);
  }, [theme]);

  const guard = (error: unknown) => setFailure(describeError(error));

  const loadConversations = useCallback(async (after?: string, refresh = false) => {
    const items = await api<Page<ConversationInfo>>("/conversations?limit=25&order=activity" +
      (after ? "&cursor=" + segment(after) : ""));
    setConversations(old => after || refresh ? mergePage(old, items.items, item => item.id) : items.items);
    if (!refresh) setCursor(items.next_cursor ?? null);
    return items.items;
  }, [api]);

  const loadTrips = useCallback(async () => {
    const rows = await api<Page<Trip>>("/trips?limit=100");
    setTrips(rows.items);
  }, [api]);

  useEffect(() => {
    let live = true;
    void loadConversations().then(rows => {
      if (!live || !first.current) return;
      first.current = false;
      if (!cidRef.current && rows.length) {
        const last = sessionStorage.getItem("travel.react.last:" + owner.id);
        const chosen = rows.find(row => row.id === last) ?? rows[0];
        navigateRef.current(kind ? workbenchPath(kind, chosen.id) : chatPath(chosen.id), { replace: true });
      }
    }).catch(error => { if (live) guard(error); });
    void loadTrips().catch(error => { if (live) guard(error); });
    return () => { live = false; };
  }, [loadConversations, loadTrips, owner.id]);

  useEffect(() => {
    setDraft(drafts.current.get(conversationId ?? "") ?? "");
    setTrip(null);
    setBinding(null);
    selection.current++;
    if (conversationId) sessionStorage.setItem("travel.react.last:" + owner.id, conversationId);
  }, [conversationId, owner.id]);

  async function createConversation(text?: string) {
    if (creatingRef.current) return;
    creatingRef.current = true;
    setCreating(true);
    try {
      const row = await api<ConversationInfo>("/conversations", {
        method: "POST", body: { title: trimTitle(text) },
      });
      setConversations(old => [row, ...old.filter(item => item.id !== row.id)]);
      return row;
    } finally { creatingRef.current = false; setCreating(false); }
  }

  async function newConversation() {
    const row = await createConversation();
    if (row) navigate("/c/" + segment(row.id));
  }

  const active = conversations.find(item => item.id === conversationId);
  const useBinding = useCallback((ref: TripRef) => {
    setBinding(original => original?.trip_id === ref.trip_id && original.revision === ref.revision ? null : original);
  }, []);
  const currentConversation = conversationId ?? "";
  const updateDraft = useCallback((text: string) => {
    drafts.current.set(currentConversation, text);
    if ((cidRef.current ?? "") === currentConversation) setDraft(text);
  }, [currentConversation]);
  const acceptDraft = useCallback((text: string) => {
    if (drafts.current.get(currentConversation)?.trim() === text) {
      updateDraft("");
      setResultTargets(previous => {
        const next = new Map(previous);
        next.delete(currentConversation);
        return next;
      });
    }
  }, [currentConversation, updateDraft]);
  const loadPendingPlan = useCallback(async (id: string, signal?: AbortSignal) => {
    const state = await api<{ pending_draft_id?: string }>(
      "/conversations/" + segment(id) + "/state", { signal });
    if (!signal?.aborted && cidRef.current === id) {
      setPendingPlan(state.pending_draft_id ? { conversationId: id, draftId: state.pending_draft_id } : undefined);
    }
  }, [api]);

  useEffect(() => {
    if (!conversationId) return;
    const controller = new AbortController();
    void loadPendingPlan(conversationId, controller.signal).catch(() => {});
    return () => controller.abort();
  }, [conversationId, loadPendingPlan]);

  const afterRun = () => {
    void loadConversations(undefined, true).catch(guard);
    void loadTrips().catch(guard);
    if (conversationId) void loadPendingPlan(conversationId).catch(() => {});
  };
  const onOpenChat = (runId?: string) => {
    afterRun();
    navigate(chatPath(conversationId), { state: runId ? { focusRun: runId } : undefined });
  };

  if (candidate && !kind) return <Navigate replace to={chatPath(conversationId)} />;
  return <WorkbenchDrafts.Provider value={workbenchDrafts.current}><Shell conversations={conversations} trips={trips}
    onOpenPendingPlan={pendingPlan && pendingPlan.conversationId === conversationId
      ? () => navigate(workbenchPath("itinerary", conversationId, { draft: pendingPlan.draftId })) : undefined}
    activeConversationId={conversationId ?? null} activeTripId={trip?.trip_id ?? null} activeTripRevision={trip?.revision ?? null}
    user={owner} theme={theme} onThemeChange={setTheme} title={kind ? workbenchTitles[kind] : active?.title ?? "旅行聊天"}
    hasMoreConversations={Boolean(cursor)} loadingMoreConversations={more}
    onLoadMoreConversations={() => {
      if (!cursor || more) return;
      setMore(true);
      void loadConversations(cursor).catch(guard).finally(() => setMore(false));
    }}
    onCreateConversation={() => { void newConversation().catch(guard); }}
    onOpenConversation={id => navigate(kind ? workbenchPath(kind, id) : chatPath(id))}
    onRenameConversation={async (id, title) => {
      const row = await api<ConversationInfo>("/conversations/" + segment(id), { method: "PATCH", body: { title } });
      setConversations(old => old.map(item => item.id === id ? { ...item, ...row } : item));
    }}
    onDeleteConversation={async id => {
      await api("/conversations/" + segment(id), { method: "DELETE" });
      drafts.current.delete(id);
      setResultTargets(previous => {
        const next = new Map(previous);
        next.delete(id);
        return next;
      });
      for (const key of workbenchDrafts.current.keys()) {
        if (JSON.parse(key)[0] === id) workbenchDrafts.current.delete(key);
      }
      scrollPositions.current.delete(id);
      const rest = conversations.filter(item => item.id !== id);
      setConversations(current => current.filter(item => item.id !== id));
      if (cidRef.current === id) navigate(rest.length ? "/c/" + segment(rest[0].id) : "/", { replace: true });
    }}
    onOpenTrip={id => {
      const generation = ++selection.current;
      setTrip(null);
      setBinding(null);
      void api<Trip>("/trips/" + segment(id)).then(row => {
        if (generation === selection.current) setTrip({ ...trips.find(item => item.trip_id === id), ...row });
      }).catch(guard);
    }}
    onLogout={() => { void logout().catch(guard); }}>
    {failure && <div className="workspace-error" role="alert">{failure}
      <button type="button" onClick={() => setFailure(undefined)}>关闭</button>
    </div>}
    {kind ? conversationId
      ? <Workbench key={JSON.stringify([conversationId, kind, new URLSearchParams(location.search).get("trip"),
          new URLSearchParams(location.search).get("suggestion")])} kind={kind} conversationId={conversationId}
          onOpenChat={onOpenChat} onSaved={afterRun} onUseInChat={(text, target) => {
            const draftText = drafts.current.get(conversationId) ?? "";
            const prefix = resultTargets.get(conversationId)?.prefix;
            updateDraft((text + (prefix && draftText.startsWith(prefix) ? draftText.slice(prefix.length) : draftText)).slice(0, 4000));
            setResultTargets(previous => {
              const next = new Map(previous);
              if (target) next.set(conversationId, { target, prefix: text });
              else next.delete(conversationId);
              return next;
            });
            onOpenChat();
          }} />
      : <WorkbenchWelcome kind={kind} creating={creating} onCreate={() => {
          void createConversation().then(row => { if (row) navigate(workbenchPath(kind, row.id)); }).catch(guard);
        }} />
      : <Conversation key={conversationId ?? "welcome"} conversationId={conversationId}
      initialTitle={active?.title} draft={draft} onDraftChange={updateDraft} onDraftAccepted={acceptDraft}
      resultTarget={resultTargets.get(currentConversation)?.target} onClearResultTarget={() => {
        setResultTargets(previous => {
          const next = new Map(previous);
          next.delete(currentConversation);
          return next;
        });
      }}
      creatingConversation={creating} scrollPositions={scrollPositions.current} onCreate={async (text, effort, mode) => {
        const row = await createConversation(text);
        if (row) {
          drafts.current.set(row.id, text ?? "");
          navigate("/c/" + segment(row.id), { state: text ? { firstMessage: text, effort, mode } : undefined });
        }
      }}
      binding={binding} trip={trip} onUsedBinding={useBinding} onBind={() => {
        if (trip) setBinding({ trip_id: trip.trip_id, revision: trip.revision });
      }} onCloseTrip={() => { selection.current++; setTrip(null); setBinding(null); }}
      onAfterRun={afterRun}
    />}
  </Shell></WorkbenchDrafts.Provider>;
}

