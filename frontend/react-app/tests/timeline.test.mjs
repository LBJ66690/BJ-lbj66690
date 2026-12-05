import assert from "node:assert/strict";
import test from "node:test";
import { makeTimeline } from "../src/state/timeline.ts";

const message = (id, role, content) => ({ id, role, content, created_at: "" });
const run = (run_id, message_id, assistant_message_id) => ({
  run_id, message_id, assistant_message_id, state: "completed", result: { assistant_text: "同一段正文" },
});

test("a regenerated reply with identical text retains its actual conversation turn and card", () => {
  const messages = [
    message("u1", "user", "一"), message("a1", "assistant", "同一段正文"),
    message("u2", "user", "二"), message("a2", "assistant", "同一段正文"),
    message("a3", "assistant", "同一段正文"),
  ];
  const runs = [run("r3", "u1", "a3"), run("r2", "u2", "a2"), run("r1", "u1", "a1")];
  assert.deepEqual(makeTimeline(messages, runs).map(row => row.id), ["u1", "r1", "u2", "r2", "r3"]);
  assert.deepEqual(makeTimeline(messages, runs, "r3").map(row => row.id), ["u1", "r1", "u2", "r2"]);
});

test("older runs still attach to their historical reply", () => {
  const messages = [message("u1", "user", "一"), message("a1", "assistant", "同一段正文")];
  assert.deepEqual(makeTimeline(messages, [run("r1", "u1")]).map(row => row.id), ["u1", "r1"]);
});
