import { ApiError, type Api, segment } from "./client";
import type { Run } from "./types";
import { applyRunEvent, createRunView, PUBLIC_RUN_EVENTS, reconcileRunSnapshot, runResumeCursor,
  type RunScope, type RunView } from "../state/runReducer";

type Listener = (view: RunView, connection: "connecting" | "online" | "recovering" | "unavailable") => void;

export function watchRun(api: Api, scope: RunScope, publish: Listener, finish: (view: RunView) => void) {
  const url = "/runs/" + segment(scope.runId);
  const signal = new AbortController();
  let view = createRunView(scope);
  let source: EventSource | undefined;
  let timer: number | undefined;
  let attempts = 0;
  let frame = 0;

  const stop = () => {
    signal.abort();
    source?.close();
    window.clearTimeout(timer);
    if (frame) cancelAnimationFrame(frame);
  };

  const terminal = () => {
    stop();
    publish(view, "online");
    finish(view);
  };

  const reconnect = () => {
    source?.close();
    source = undefined;
    if (signal.signal.aborted) return;
    publish(view, "recovering");
    timer = window.setTimeout(check, Math.min(2000, 150 * 2 ** attempts++));
  };

  async function check() {
    try {
      const snapshot = await api<Run>(url, { signal: signal.signal });
      if (signal.signal.aborted) return;
      view = reconcileRunSnapshot(view, scope, snapshot);
      const after = runResumeCursor(view);
      if (after === null) return terminal();
      const current = source = new EventSource("/api/v2" + url + "/events?after_seq=" + after);
      const isCurrent = () => !signal.signal.aborted && source === current;
      current.onopen = () => {
        if (!isCurrent()) return;
        attempts = 0;
        publish(view, "online");
      };
      current.onerror = () => { if (isCurrent()) reconnect(); };
      for (const type of PUBLIC_RUN_EVENTS) {
        current.addEventListener(type, (event: MessageEvent<string>) => {
          if (!isCurrent()) return;
          let packet: unknown;
          try { packet = JSON.parse(event.data); } catch { return; }
          const next = applyRunEvent(view, scope, packet);
          if (next === view) return;
          view = next;
          if (view.state !== "running") return terminal();
          if (!frame) frame = requestAnimationFrame(() => {
            frame = 0;
            if (!signal.signal.aborted) publish(view, source ? "online" : "recovering");
          });
        });
      }
    } catch (error) {
      if (signal.signal.aborted) return;
      if (error instanceof ApiError && [401, 403, 404, 410].includes(error.status)) {
        stop();
        publish(view, "unavailable");
      } else reconnect();
    }
  }

  publish(view, "connecting");
  void check();
  return stop;
}

