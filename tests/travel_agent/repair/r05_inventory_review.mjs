import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { test } from "node:test";

test("inventory toggle renders readability and binding independently", async () => {
  const nodes = new Map();
  function node(id) {
    if (!nodes.has(id)) nodes.set(id, {
      listeners: {},
      addEventListener(type, listener) { this.listeners[type] = listener; },
      replaceChildren(...items) { this.items = items; },
      focus() {},
    });
    return nodes.get(id);
  }
  const skills = [
    { name: "甲", binding_status: "disabled", readable: true },
    { name: "乙", binding_status: "unbound", readable: false },
    { name: "丙", binding_status: "bound", readable: true },
    { name: "旧版" },
  ];
  const document = { getElementById: node, createElement: () => ({}) };
  const fetch = async path => path.endsWith("/auth/me")
    ? { ok: false, status: 401, text: async () => "" }
    : { ok: true, text: async () => JSON.stringify({ services: [], skills }) };
  const source = readFileSync(new URL("../../../frontend/chat/chat.js", import.meta.url), "utf8");
  runInNewContext(source, { document, fetch, window: { addEventListener() {} } });
  await node("skill-inventory").listeners.toggle({ target: { open: true } });
  assert.deepEqual(node("skill-inventory-items").items.map(item => item.textContent), [
    "甲 · 规程可读 · 已停用", "乙 · 规程不可读 · 清单未绑定", "丙 · 规程可读 · 清单已绑定", "旧版 · 绑定状态未知",
  ]);
});
