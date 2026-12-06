const TERMINAL_STATES = [
  "completed",
  "partial",
  "needs_input",
  "failed",
  "cancelled",
  "interrupted",
] as const;

const TERMINAL_EVENTS = {
  "run.completed": "completed",
  "run.partial": "partial",
  "run.needs_input": "needs_input",
  "run.failed": "failed",
  "run.cancelled": "cancelled",
  "run.interrupted": "interrupted",
} as const;

const ACTIVITY_EVENTS = [
  "capability.discovered",
  "tool.schema.exposed",
  "skill.read.started",
  "skill.read.finished",
  "observation.page.read",
  "answer.completed",
] as const;

export const PUBLIC_RUN_EVENTS = [
  "run.started",
  "tool.started",
  "tool.finished",
  "answer.started",
  "answer.delta",
  "answer.reset",
  ...ACTIVITY_EVENTS,
  ...Object.keys(TERMINAL_EVENTS),
] as const;

const PUBLIC_EVENT_TYPES = new Set<string>(PUBLIC_RUN_EVENTS);
const ACTIVITY_EVENT_TYPES = new Set<string>(ACTIVITY_EVENTS);

type TerminalState = typeof TERMINAL_STATES[number];
type JsonObject = Readonly<Record<string, unknown>>;

export type RunScope = Readonly<{
  ownerId: string;
  conversationId: string;
  runId: string;
}>;

type ToolStatus = Readonly<{
  id: string;
  name: string;
  phase: "started" | "finished";
  status?: string;
  elapsed_ms?: number;
  cache_reused?: boolean;
}>;

type ToolActivity = Readonly<{
  call_id: string;
  name: string;
  status: string;
  elapsed_ms?: number;
  cache_reused?: boolean;
}>;

type PublicResult = Readonly<{
  assistant_text: string;
  result?: JsonObject;
  uncertainties?: readonly string[];
  sources?: readonly JsonObject[];
  tool_activity?: readonly ToolActivity[];
}>;

export type RunView = Readonly<{
  scope: RunScope;
  state: "running" | TerminalState;
  lastSeq: number;
  candidate: Readonly<{ id: string; text: string }> | null;
  tools: readonly ToolStatus[];
  activity: readonly Readonly<{ seq: number; label: string }>[];
  result: PublicResult | null;
  canRegenerate: boolean | undefined;
}>;

export function createRunView(scope: RunScope): RunView {
  return {
    scope: { ...scope },
    state: "running",
    lastSeq: 0,
    candidate: null,
    tools: [],
    activity: [],
    result: null,
    canRegenerate: undefined,
  };
}

function object(value: unknown): JsonObject | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? value as JsonObject
    : null;
}

function sameScope(left: RunScope, right: RunScope): boolean {
  return left.ownerId === right.ownerId && left.conversationId === right.conversationId &&
    left.runId === right.runId;
}

function normalizeLabel(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function mergeDisclosureActivity(current: RunView["activity"], incoming: unknown): RunView["activity"] {
  if (!Array.isArray(incoming)) return current;
  const bySeq = new Map(current.map(item => [item.seq, item]));
  for (const value of incoming) {
    const row = object(value);
    if (!row) continue;
    const { seq } = row;
    const label = normalizeLabel(row.label);
    if (typeof seq === "number" && Number.isSafeInteger(seq) && seq > 0 && label && !bySeq.has(seq)) {
      bySeq.set(seq, { seq, label });
    }
  }
  return bySeq.size === current.length ? current : Array.from(bySeq.values()).sort((a, b) => a.seq - b.seq);
}

function readToolActivity(value: unknown): ToolActivity[] | undefined {
  if (!Array.isArray(value)) return undefined;
  return value.flatMap((entry: unknown) => {
    const tool = object(entry);
    if (!tool) return [];
    const { call_id, name, status, elapsed_ms, cache_reused } = tool;
    if (typeof call_id !== "string" || typeof name !== "string" || typeof status !== "string") return [];
    return [{
      call_id, name, status,
      ...(typeof elapsed_ms === "number" && Number.isFinite(elapsed_ms) && elapsed_ms >= 0 ? { elapsed_ms } : {}),
      ...(typeof cache_reused === "boolean" ? { cache_reused } : {}),
    }];
  });
}

function terminalResult(value: unknown): PublicResult | null {
  const payload = object(value);
  if (!payload || typeof payload.assistant_text !== "string") return null;
  const result = object(payload.result);
  const uncertainties = Array.isArray(payload.uncertainties)
    ? payload.uncertainties.filter((item): item is string => typeof item === "string")
    : undefined;
  const sources = Array.isArray(payload.sources)
    ? payload.sources.map(object).filter((item): item is JsonObject => item !== null)
    : undefined;
  const activity = readToolActivity(payload.tool_activity);
  return {
    assistant_text: payload.assistant_text,
    ...(result ? { result } : {}),
    ...(uncertainties ? { uncertainties } : {}),
    ...(sources ? { sources } : {}),
    ...(activity ? { tool_activity: activity } : {}),
  };
}

function finish(view: RunView, state: TerminalState, payload: JsonObject): RunView {
  return {
    ...view,
    state,
    candidate: null,
    result: terminalResult(payload.result),
    canRegenerate: typeof payload.can_regenerate === "boolean"
      ? payload.can_regenerate
      : view.canRegenerate,
  };
}

function toolStatus(view: RunView, type: "tool.started" | "tool.finished", payload: JsonObject): RunView {
  const id = payload.call_id ?? payload.id;
  if (typeof id !== "string" || !id) return view;

  const previous = view.tools.find(tool => tool.id === id);
  const reportedName = payload.name ?? payload.tool;
  const name = typeof reportedName === "string" && reportedName ? reportedName : previous?.name;
  if (!name) return view;

  const status = typeof payload.status === "string" ? payload.status : undefined;
  // An I/O return can precede typed observation validation for independent reads.
  const verified = type === "tool.finished" && (status === "PASS" || status === "FAIL");
  if (previous?.phase === "finished" && (previous.status !== "returned" || !verified)) return view;
  const tool: ToolStatus = {
    id,
    name,
    phase: type === "tool.started" ? "started" : "finished",
    ...(status ? { status } : {}),
    ...(typeof payload.elapsed_ms === "number" && Number.isFinite(payload.elapsed_ms) && payload.elapsed_ms >= 0
      ? { elapsed_ms: payload.elapsed_ms } : {}),
    ...(object(payload.cache_reuse)?.cache_hit === true ? { cache_reused: true } : {}),
  };
  return {
    ...view,
    tools: previous ? view.tools.map(item => item.id === id ? tool : item) : [...view.tools, tool],
  };
}

export function applyRunEvent(view: RunView, scope: RunScope, value: unknown): RunView {
  const event = object(value);
  if (!event || view.state !== "running" || !sameScope(view.scope, scope) || event.run_id !== view.scope.runId) {
    return view;
  }

  const { seq, type } = event;
  const payload = object(event.payload);
  if (!payload || typeof type !== "string" || !PUBLIC_EVENT_TYPES.has(type) ||
      typeof seq !== "number" || !Number.isSafeInteger(seq) || seq <= view.lastSeq) {
    return view;
  }

  const next = { ...view, lastSeq: seq };
  if (ACTIVITY_EVENT_TYPES.has(type)) {
    const label = normalizeLabel(payload.label);
    return label ? { ...next, activity: [...view.activity, { seq, label }] } : next;
  }
  const answerId = payload.answer_id;
  switch (type) {
    case "answer.started":
      if (payload.mode !== "stream" || typeof answerId !== "string" || !answerId ||
          answerId === next.candidate?.id) return next;
      return { ...next, candidate: { id: answerId, text: "" } };
    case "answer.delta":
      if (!next.candidate || next.candidate.id !== answerId || typeof payload.delta !== "string") return next;
      return { ...next, candidate: { ...next.candidate, text: next.candidate.text + payload.delta } };
    case "answer.reset":
      return next.candidate?.id === answerId ? { ...next, candidate: null } : next;
    case "tool.started":
    case "tool.finished":
      return toolStatus(next, type, payload);
    case "run.started":
      return next;
    default:
      return finish(next, TERMINAL_EVENTS[type as keyof typeof TERMINAL_EVENTS], payload);
  }
}

export function reconcileRunSnapshot(view: RunView, scope: RunScope, value: unknown): RunView {
  const snapshot = object(value);
  if (!snapshot || !sameScope(view.scope, scope) || snapshot.run_id !== view.scope.runId ||
      (snapshot.conversation_id !== undefined && snapshot.conversation_id !== scope.conversationId)) return view;

  const state = TERMINAL_STATES.find(item => item === snapshot.state);
  if (state === undefined) return view;
  const activity = mergeDisclosureActivity(view.activity, snapshot.disclosure_activity);
  return finish({ ...view, activity }, state, snapshot);
}

export function runResumeCursor(view: RunView): number | null {
  return view.state === "running" ? view.lastSeq : null;
}
