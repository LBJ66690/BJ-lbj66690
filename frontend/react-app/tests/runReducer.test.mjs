import assert from "node:assert/strict";
import { test } from "node:test";
import {
  PUBLIC_RUN_EVENTS,
  applyRunEvent,
  createRunView,
  reconcileRunSnapshot,
  runResumeCursor,
} from "../src/state/runReducer.ts";

const scope = { ownerId: "owner-1", conversationId: "conversation-1", runId: "run-1" };

function event(seq, type, payload = {}, run_id = scope.runId) {
  return { seq, run_id, type, payload, created_at: "2026-12-04T12:00:00Z" };
}

function replay(...events) {
  return events.reduce((view, next) => applyRunEvent(view, scope, next), createRunView(scope));
}

test("public subscription skips internal events and accepts increasing cursors with gaps", () => {
  assert.ok(PUBLIC_RUN_EVENTS.includes("answer.delta"));
  assert.ok(!PUBLIC_RUN_EVENTS.includes("model.finished"));
  const view = replay(
    event(1, "run.started"),
    event(2, "model.finished", { reasoning: "hidden" }),
    event(4, "answer.started", { answer_id: "draft-1", mode: "stream" }),
    event(9, "answer.delta", { answer_id: "draft-1", delta: "黄果树" }),
  );
  assert.equal(view.lastSeq, 9);
  assert.deepEqual(view.candidate, { id: "draft-1", text: "黄果树" });
  assert.equal(applyRunEvent(view, scope, event(9, "answer.delta", { answer_id: "draft-1", delta: "重复" })), view);
  assert.ok(!JSON.stringify(view).includes("hidden"));
});

test("old owners, conversations, runs, and malformed events cannot change the active view", () => {
  const view = createRunView(scope);
  for (const otherScope of [
    { ...scope, ownerId: "owner-2" },
    { ...scope, conversationId: "conversation-2" },
    { ...scope, runId: "run-2" },
  ]) {
    assert.equal(applyRunEvent(view, otherScope, event(1, "run.started")), view);
    assert.equal(reconcileRunSnapshot(view, otherScope, { state: "completed", run_id: "run-1" }), view);
  }
  assert.equal(applyRunEvent(view, scope, event(1, "run.started", {}, "run-2")), view);
  for (const invalid of [null, [], event("1", "run.started"), event(0, "run.started"), event(1, "run.started", null)]) {
    assert.equal(applyRunEvent(view, scope, invalid), view);
  }
});

test("reset affects only the active answer and a fresh candidate replaces the previous text", () => {
  const view = replay(
    event(1, "answer.started", { answer_id: "draft-1", mode: "stream" }),
    event(2, "answer.delta", { answer_id: "draft-1", delta: "第一版" }),
    event(3, "answer.reset", { answer_id: "older", reason: "repair" }),
    event(4, "answer.started", { answer_id: "draft-2", mode: "stream" }),
    event(5, "answer.delta", { answer_id: "draft-1", delta: "迟到" }),
    event(6, "answer.delta", { answer_id: "draft-2", delta: "第二版" }),
  );
  assert.deepEqual(view.candidate, { id: "draft-2", text: "第二版" });
  const cleared = applyRunEvent(view, scope, event(7, "answer.reset", { answer_id: "draft-2", reason: "repair" }));
  assert.equal(cleared.candidate, null);
  const invalid = applyRunEvent(cleared, scope, event(8, "answer.started", { answer_id: "draft-3", mode: "buffered" }));
  assert.equal(invalid.candidate, null);
});

test("disclosure labels survive a reconnect and answer completion leaves the run active", () => {
  const discovery = event(2, "capability.discovered", { label: "已查看可用能力", capability_id: "private" });
  const view = replay(
    event(1, "run.started"),
    discovery,
    event(3, "tool.schema.exposed", { label: "已加载路线查询能力" }),
    event(4, "skill.read.started", { label: "正在读取旅行说明" }),
  );
  assert.deepEqual(view.activity.map(item => item.label), [
    "已查看可用能力", "已加载路线查询能力", "正在读取旅行说明",
  ]);
  const snapshot = { run_id: scope.runId, state: "running", result: null };
  let resumed = reconcileRunSnapshot(view, scope, snapshot);
  assert.equal(runResumeCursor(resumed), 4);
  assert.equal(applyRunEvent(resumed, scope, discovery), resumed);
  for (const item of [
    event(5, "skill.read.finished", { label: "已读取旅行说明" }, "run-2"),
    event(5, "skill.read.finished", { label: "已读取旅行说明" }),
    event(6, "observation.page.read", { label: "已查看更多结果" }),
    event(7, "observation.page.read", { label: null, cursor: "private" }),
    event(8, "answer.started", { answer_id: "draft-1", mode: "stream" }),
    event(9, "answer.delta", { answer_id: "draft-1", delta: "候选正文" }),
    event(10, "answer.completed", { label: "已整理回答" }),
  ]) {
    resumed = applyRunEvent(resumed, scope, item);
  }
  assert.deepEqual(resumed.activity.map(item => item.label), [
    "已查看可用能力", "已加载路线查询能力", "正在读取旅行说明", "已读取旅行说明", "已查看更多结果", "已整理回答",
  ]);
  assert.ok(!JSON.stringify(resumed).includes("private"));
  assert.equal(resumed.state, "running");
  assert.equal(runResumeCursor(resumed), 10);
  assert.equal(resumed.candidate.text, "候选正文");
  const terminal = applyRunEvent(resumed, scope, event(11, "run.completed", { result: { assistant_text: "最终正文" } }));
  assert.equal(terminal.state, "completed");
  assert.equal(terminal.result.assistant_text, "最终正文");
  assert.equal(terminal.activity, resumed.activity);
});

test("same-name tool calls stay distinct and only sanctioned status fields reach the view", () => {
  const view = replay(
    event(1, "tool.started", { call_id: "call-1", tool: "map", private_argument: "private" }),
    event(2, "tool.started", { call_id: "call-2", tool: "map" }),
    event(5, "tool.finished", { id: "call-1", status: "ok", raw_provider: "private" }),
    event(6, "tool.finished", { call_id: "call-2", status: "no_evidence" }),
  );
  assert.deepEqual(view.tools, [
    { id: "call-1", name: "map", phase: "finished", status: "ok" },
    { id: "call-2", name: "map", phase: "finished", status: "no_evidence" },
  ]);
  assert.ok(!JSON.stringify(view).includes("private"));
});

test("actual read progress is reconciled to its verified status by call ID", () => {
  const view = replay(
    event(1, "tool.started", { call_id: "call-1", tool: "route" }),
    event(2, "tool.finished", { id: "call-1", status: "returned" }),
    event(3, "tool.started", { call_id: "call-1", tool: "route" }),
    event(4, "tool.finished", { id: "call-1", status: "FAIL" }),
    event(5, "tool.finished", { id: "call-1", status: "PASS" }),
  );
  assert.deepEqual(view.tools, [{ id: "call-1", name: "route", phase: "finished", status: "FAIL" }]);
});

test("terminal event replaces the draft and ignores all later events", () => {
  const terminalResult = {
    assistant_text: "最终正文",
    result: { kind: "itinerary", day_plans: [] },
    tool_activity: [{ call_id: "call-1", name: "route", status: "ok", elapsed_ms: 31 }],
  };
  const view = replay(
    event(1, "answer.started", { answer_id: "draft-1", mode: "stream" }),
    event(2, "answer.delta", { answer_id: "draft-1", delta: "旧稿" }),
    event(5, "run.completed", { result: { ...terminalResult, trace: "private" }, can_regenerate: false, trace: "private" }),
  );
  assert.equal(view.state, "completed");
  assert.equal(view.candidate, null);
  assert.deepEqual(view.result, terminalResult);
  assert.equal(view.canRegenerate, false);
  assert.equal(runResumeCursor(view), null);
  assert.equal(applyRunEvent(view, scope, event(6, "run.failed")), view);
  assert.equal(applyRunEvent(view, scope, event(7, "answer.started", { answer_id: "draft-2", mode: "stream" })), view);
});

test("running snapshot resumes the applied cursor or zero after refresh, and terminal snapshot stops replay", () => {
  const running = { run_id: scope.runId, state: "running", result: null, last_seq: 99 };
  const reconnecting = replay(
    event(3, "answer.started", { answer_id: "draft-1", mode: "stream" }),
    event(5, "answer.delta", { answer_id: "draft-1", delta: "旧稿" }),
  );
  assert.equal(runResumeCursor(reconcileRunSnapshot(reconnecting, scope, running)), 5);
  assert.equal(runResumeCursor(reconcileRunSnapshot(createRunView(scope), scope, running)), 0);

  const stale = { ...running, run_id: "run-2" };
  assert.equal(reconcileRunSnapshot(reconnecting, scope, stale), reconnecting);

  const cancelled = { ...running, state: "cancelled", can_regenerate: false };
  const stopped = reconcileRunSnapshot(reconnecting, scope, cancelled);
  assert.equal(stopped.state, "cancelled");
  assert.equal(stopped.candidate, null);
  assert.equal(stopped.result, null);
  assert.equal(stopped.canRegenerate, false);
  assert.equal(runResumeCursor(stopped), null);

  const receipt = { assistant_text: "已确认", result: { kind: "patch_receipt", save_status: "saved" } };
  const restored = reconcileRunSnapshot(createRunView(scope), scope, { ...running, state: "completed", result: receipt });
  assert.deepEqual(restored.result, receipt);
  assert.equal(runResumeCursor(restored), null);
  assert.equal(reconcileRunSnapshot(restored, scope, running), restored);
});

test("terminal snapshot restores missed disclosure labels without replacing previously seen events", () => {
  const view = replay(event(4, "skill.read.started", { label: "正在读取旅行规程" }));
  const snapshot = {
    run_id: scope.runId, conversation_id: scope.conversationId, state: "completed",
    disclosure_activity: [
      { seq: 11, label: "答复已整理" },
      { seq: 4, label: "重复标签" },
      { seq: 3, label: " 已加载路线查询能力 ", capability_id: "private" },
      { seq: 8, label: "已展开更多查询资料" },
      { seq: 8, label: "重复标签" },
      { seq: 0, label: "非法序号" },
      { seq: "12", label: "非法序号" },
      { seq: 13, label: "  " },
      { seq: 14, label: null },
    ],
    result: { assistant_text: "最终正文" },
  };
  assert.equal(reconcileRunSnapshot(view, scope, { ...snapshot, state: "running" }), view);
  const terminal = reconcileRunSnapshot(view, scope, snapshot);
  assert.equal(terminal.state, "completed");
  assert.equal(terminal.result.assistant_text, "最终正文");
  assert.equal(runResumeCursor(terminal), null);
  assert.deepEqual(terminal.activity, [
    { seq: 3, label: "已加载路线查询能力" },
    { seq: 4, label: "正在读取旅行规程" },
    { seq: 8, label: "已展开更多查询资料" },
    { seq: 11, label: "答复已整理" },
  ]);
  assert.equal(reconcileRunSnapshot(view, scope, { ...snapshot, conversation_id: "conversation-2" }), view);
});
