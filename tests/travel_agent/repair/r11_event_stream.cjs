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
  append(...children) {
    for (const child of children) {
      this.children.push(child);
      child.parent = this;
      child.isConnected = true;
    }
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
const input = JSON.parse(fs.readFileSync(0, "utf8"));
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
replay();
`, { document, EventSource: Stream, input, assert }).catch(error => {
  console.error(error);
  process.exitCode = 1;
});
