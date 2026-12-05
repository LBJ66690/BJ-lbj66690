"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

class Element {
  children = [];
  classList = { add() {} };
  dataset = {};
  textContent = "";
  isConnected = false;
  scrollHeight = 0;
  scrollTop = 0;
  clientHeight = 0;

  addEventListener() {}
  setAttribute() {}
  set innerHTML(_) { throw new Error("stream text must not use innerHTML"); }
  replaceChildren(...children) {
    for (const child of this.children) child.isConnected = false;
    this.children = [];
    this.append(...children);
  }
  remove() {
    this.parent.children = this.parent.children.filter(child => child !== this);
    this.isConnected = false;
  }
  append(...children) {
    for (const child of children) {
      if (child.parent) child.remove();
      this.children.push(child);
      child.parent = this;
      child.isConnected = true;
    }
  }
  insertBefore(child, before) {
    if (child.parent) child.remove();
    const index = this.children.indexOf(before);
    this.children.splice(index, 0, child);
    child.parent = this;
    child.isConnected = true;
  }
  replaceWith(node) {
    const location = this.parent.children.indexOf(this);
    this.parent.children[location] = node;
    node.parent = this.parent;
    node.isConnected = true;
    this.isConnected = false;
  }
}

class Stream {
  listeners = new Map();

  constructor(url) { this.url = url; }

  addEventListener(type, listener) { this.listeners.set(type, listener); }
  close() { this.closed = true; }

  dispatch(event) {
    this.listeners.get(event.type)?.({ data: JSON.stringify(event) });
  }
}

const elements = new Map();
const document = {
  createElement: () => new Element(),
  getElementById(id) {
    if (!elements.has(id)) elements.set(id, new Element());
    return elements.get(id);
  },
};
const v2 = process.argv.includes("--v2-stream");
const input = v2 ? null : JSON.parse(fs.readFileSync(0, "utf8"));
const source = fs.readFileSync(process.argv[2], "utf8");
assert.match(source, /\nboot\(\);\s*$/);
vm.runInNewContext(source.replace(/\nboot\(\);\s*$/, "") + `
function openStream(events) {
  const placeholder = assistantPlaceholder();
  log.append(placeholder);
  state.running = true;
  connect(events[0].run_id, 0, placeholder);
  return { placeholder, stream: state.source };
}
async function replay() {
  const old = input.old && openStream(input.old);
  let finishCancel;
  let pendingStop;
  if (old) {
    api = (path, options) => {
      assert.equal(path, "/runs/" + input.old[0].run_id + "/cancel");
      assert.equal(options.method, "POST");
      return new Promise(resolve => { finishCancel = resolve; });
    };
    pendingStop = stop();
    for (const event of input.old) old.stream.dispatch(event);
    assert.equal(state.running, false);
    assert.equal(old.stream.closed, true);
  }
  const current = openStream(input.current);
  if (old) {
    const status = $("status").textContent;
    finishCancel({ state: "cancelled" });
    await pendingStop;
    assert.equal($("status").textContent, status, "old cancel response overwrote status");
    old.stream.onerror();
    for (const event of input.old) old.stream.dispatch(event);
    assert.equal(state.activeRun, input.current[0].run_id, "old events changed active run");
    assert.equal(state.lastSeq, 0, "old events moved the new run cursor");
    assert.equal(state.placeholder, current.placeholder);
    assert.equal(current.placeholder.isConnected, true);
    assert.equal(current.stream.closed, undefined);
    assert.equal($("status").textContent, status);
  }
  // A closed connection can also have queued events after reconnecting to the same run.
  connect(state.activeRun, 0, current.placeholder);
  current.stream.dispatch(input.current.at(-1));
  assert.equal(state.lastSeq, 0, "old connection moved the reconnected cursor");
  for (const event of input.current) state.source?.dispatch(event);
  assert.equal(state.running, false);
  assert.equal(current.placeholder.isConnected, false);
  const latest = log.children.at(-1);
  assert.equal(latest.dataset.runId, input.current[0].run_id);
  const payload = input.current.at(-1).payload.result;
  if (payload?.result?.kind === "candidate_choices") {
    const collect = node => [node.dataset.candidateId, ...node.children.flatMap(collect)].filter(Boolean);
    assert.equal(JSON.stringify(collect(latest)), JSON.stringify(payload.result.options.map(option => option.id)));
  }
}
async function replayV2() {
  const find = (node, key, value) => {
    if (node.dataset[key] === value) return node;
    return node.children.map(child => find(child, key, value)).find(Boolean);
  };
  const text = node => [node.textContent, ...node.children.map(text)].join(" ");
  const packet = (seq, type, payload, run_id = "new-run") => ({ seq, type, payload, run_id });
  const { stream, placeholder } = openStream([packet(1, "run.started", {})]);
  const send = (seq, type, payload) => stream.dispatch(packet(seq, type, payload));
  send(1, "run.started", {});
  send(3, "tool.started", { call_id: "weather-1", tool: "weather_forecast", arguments: "private arguments" });
  send(4, "tool.started", { call_id: "weather-2", tool: "weather_forecast" });
  send(7, "tool.finished", { id: "weather-1", name: "weather_forecast", status: "PASS",
    elapsed_ms: 60, summary: "贵阳降雨概率 73%", observed: "private receipt" });
  const panel = find(placeholder, "toolActivity", "");
  assert.ok(panel, "actual tool activity should be rendered");
  assert.equal(panel.open, true);
  assert.match(text(find(panel, "toolCallId", "weather-1")), /查询天气.*已完成.*60 ms.*73%/);
  assert.match(text(find(panel, "toolCallId", "weather-2")), /查询天气.*进行中/);
  assert.doesNotMatch(text(panel), /private|weather_forecast/);

  send(11, "answer.started", { answer_id: "attempt-1", attempt: 1, mode: "stream" });
  const body = find(placeholder, "answerCandidate", "");
  assert.equal(body.hidden, true);
  send(12, "answer.delta", { answer_id: "attempt-1", delta: "<img onerror='secret'> 安顺" });
  assert.equal(body.hidden, false);
  assert.equal(body.textContent, "<img onerror='secret'> 安顺");
  assert.match(text(placeholder), /待核对/);
  send(12, "answer.delta", { answer_id: "attempt-1", delta: "重复" });
  send(15, "answer.reset", { answer_id: "wrong-candidate", reason: "repair" });
  stream.dispatch(packet(99, "answer.delta", { answer_id: "attempt-1", delta: "串跑" }, "old-run"));
  assert.equal(state.lastSeq, 15);
  assert.equal(body.textContent, "<img onerror='secret'> 安顺");

  send(18, "answer.reset", { answer_id: "attempt-1", reason: "repair" });
  assert.equal(body.hidden, true);
  assert.equal(body.textContent, "");
  send(19, "answer.started", { answer_id: "attempt-2", attempt: 2, mode: "stream" });
  send(23, "answer.delta", { answer_id: "attempt-1", delta: "迟到" });
  send(25, "answer.delta", { answer_id: "attempt-2", delta: "重新核对" });
  assert.equal(body.textContent, "重新核对");

  let snapshots = 0;
  api = async (path, options) => {
    assert.equal(path, "/runs/new-run");
    assert.equal(options, undefined, "resume must use GET and never submit a message");
    ++snapshots;
    return { run_id: "new-run", state: "running", last_seq: 40 };
  };
  await stream.onerror();
  assert.equal(snapshots, 1);
  assert.equal(stream.closed, true);
  const resumed = state.source;
  assert.match(resumed.url, /after_seq=25$/);
  stream.dispatch(packet(42, "answer.delta", { answer_id: "attempt-2", delta: "旧连接" }));
  assert.equal(body.textContent, "重新核对");
  resumed.dispatch(packet(29, "answer.delta", { answer_id: "attempt-2", delta: "后的候选" }));
  resumed.dispatch(packet(33, "tool.finished", { call_id: "weather-2", status: "no_evidence" }));
  assert.match(text(find(panel, "toolCallId", "weather-2")), /无有效资料/);
  assert.equal(body.textContent, "重新核对后的候选");

  resumed.dispatch(packet(38, "run.completed", {
    result: { assistant_text: "最终正文", result: { kind: "answer" },
      tool_activity: [{ call_id: "weather-1", name: "weather_forecast", status: "PASS", elapsed_ms: 60 }] }
  }));
  const latest = log.children.at(-1);
  assert.equal(latest.dataset.runId, "new-run");
  assert.equal(placeholder.isConnected, false);
  assert.match(text(latest), /最终正文/);
  assert.doesNotMatch(text(latest), /待核对|重新核对后的候选/);
  assert.equal(find(latest, "toolActivity", ""), panel, "finished bubble preserves only actual tool activity");
  assert.equal(panel.open, false);
  assert.match(text(find(panel, "toolCallId", "weather-1")), /73%/);
  assert.equal(state.running, false);
  await resumed.onerror();
  assert.equal(snapshots, 1, "normal terminal close does not reconnect");
  assert.equal(log.children.length, 1);

  const reconnect = openStream([packet(1, "run.started", {}, "get-terminal")]);
  reconnect.stream.dispatch(packet(2, "answer.started", { answer_id: "draft", mode: "stream" }, "get-terminal"));
  reconnect.stream.dispatch(packet(4, "answer.delta", { answer_id: "draft", delta: "旧候选" }, "get-terminal"));
  api = async (path, options) => {
    assert.equal(path, "/runs/get-terminal");
    assert.equal(options, undefined);
    return { run_id: "get-terminal", state: "completed",
      result: { assistant_text: "服务器终稿", result: { kind: "answer" },
        tool_activity: [{ call_id: "recorded-route", name: "route", status: "partial", elapsed_ms: 42 }] } };
  };
  await reconnect.stream.onerror();
  const recovered = log.children.at(-1);
  assert.equal(state.source, null);
  assert.equal(recovered.dataset.runId, "get-terminal");
  assert.match(text(recovered), /服务器终稿/);
  assert.doesNotMatch(text(recovered), /旧候选/);
  assert.match(text(find(recovered, "toolCallId", "recorded-route")), /查询地图路线.*部分成功.*42 ms/);

  const pending = openStream([packet(1, "run.started", {}, "pending-old")]);
  let snapshotResponse;
  api = () => new Promise(resolve => { snapshotResponse = resolve; });
  const recovering = pending.stream.onerror();
  const switched = openStream([packet(1, "run.started", {}, "switched")]);
  snapshotResponse({ run_id: "pending-old", state: "completed", result: { assistant_text: "旧会话响应" } });
  await recovering;
  assert.equal(state.source, switched.stream);
  assert.equal(state.activeRun, "switched");
  assert.equal(state.lastSeq, 0);
  assert.doesNotMatch(text(log), /旧会话响应/);
}
v2 ? replayV2() : replay();
`, { document, EventSource: Stream, input, assert, v2, setTimeout, clearTimeout }).catch(error => {
  console.error(error);
  process.exitCode = 1;
});
