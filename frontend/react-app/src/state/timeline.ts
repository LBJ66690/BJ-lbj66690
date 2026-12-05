import type { Message, Run } from "../api/types";

export type TimelineMessage = {
  id: string; role: "user" | "assistant"; text: string; runId?: string;
  state?: Run["state"]; result?: Run["result"]; canRegenerate?: boolean;
};

export function mergePage<T>(previous: readonly T[], incoming: readonly T[], key: (item: T) => string): T[] {
  const items = new Map(previous.map(item => [key(item), item]));
  for (const item of incoming) items.set(key(item), item);
  return [...items.values()];
}

export function makeTimeline(messages: readonly Message[], runs: readonly Run[], activeRun?: string): TimelineMessage[] {
  const byMessage = new Map<string, Run[]>();
  const byReply = new Map<string, Run>();
  for (const r of [...runs].reverse()) {
    if (r.state === "running") continue;
    if (r.assistant_message_id) {
      byReply.set(r.assistant_message_id, r);
      continue;
    }
    if (!r.message_id || r.run_id === activeRun) continue;
    const group = byMessage.get(r.message_id) ?? [];
    group.push(r);
    byMessage.set(r.message_id, group);
  }
  const result: TimelineMessage[] = [];
  let turn: Message | undefined;
  let used = new Set<string>();
  const appendPending = () => {
    if (!turn) return;
    for (const run of byMessage.get(turn.id) ?? []) {
      if (used.has(run.run_id)) continue;
      result.push({ id: run.run_id, role: "assistant", text: run.result?.assistant_text ?? "",
        runId: run.run_id, state: run.state, result: run.result, canRegenerate: run.can_regenerate });
    }
  };
  for (const message of messages) {
    if (message.role === "user") {
      appendPending();
      turn = message;
      used = new Set();
      result.push({ id: message.id, role: "user", text: message.content });
      continue;
    }
    const exact = byReply.get(message.id);
    if (exact && exact.run_id === activeRun) continue;
    const run = exact ?? (turn && byMessage.get(turn.id)?.find(item =>
      !used.has(item.run_id) && item.result?.assistant_text === message.content));
    if (run) used.add(run.run_id);
    if (!run && activeRun && runs.some(item => item.run_id === activeRun &&
            !item.assistant_message_id && item.message_id === turn?.id && item.result?.assistant_text === message.content)) continue;
    result.push({ id: run?.run_id ?? message.id, role: "assistant", text: message.content,
      runId: run?.run_id, state: run?.state, result: run?.result, canRegenerate: run?.can_regenerate });
  }
  appendPending();
  return result;
}

