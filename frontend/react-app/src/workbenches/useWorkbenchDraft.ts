import { createContext, useCallback, useContext, useRef, useState, type Dispatch, type SetStateAction } from "react";

export const WorkbenchDrafts = createContext<Map<string, unknown> | null>(null);

export function useWorkbenchDraft<T>(conversationId: string, kind: string, initial: T | (() => T), tripId?: string): [T, Dispatch<SetStateAction<T>>] {
  const shared = useContext(WorkbenchDrafts);
  const local = useRef(new Map<string, unknown>());
  const drafts = shared ?? local.current;
  const key = JSON.stringify([conversationId, kind, tripId]);
  const [, redraw] = useState(0);
  const value = drafts.has(key) ? drafts.get(key) as T
    : typeof initial === "function" ? (initial as () => T)() : initial;
  const setDraft = useCallback<Dispatch<SetStateAction<T>>>(update => {
    const original = drafts.has(key) ? drafts.get(key) as T : value;
    const next = typeof update === "function" ? (update as (previous: T) => T)(original) : update;
    drafts.set(key, next);
    redraw(version => version + 1);
  }, [drafts, key, value]);
  return [value, setDraft];
}
