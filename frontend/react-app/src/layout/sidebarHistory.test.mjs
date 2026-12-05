import assert from "node:assert/strict";
import { test } from "node:test";
import { conversationTitle, groupConversations } from "./sidebarHistory.ts";

const now = new Date("2026-12-04T16:30:00Z");

test("activity groups follow Shanghai midnight and sort by latest known activity", () => {
  const conversations = [
    { id: "old", title: "往返交通", created_at: "2026-12-02T12:00:00Z" },
    { id: "today", title: "酒店", created_at: "2026-12-04T16:08:00Z" },
    { id: "yesterday", title: "博物馆", created_at: "2026-12-04T15:59:00Z" },
    { id: "recent", title: "贵州周末", created_at: "2026-12-01T05:00:00Z",
      last_message_at: "2026-12-05T00:20:00+08:00", updated_at: "2026-12-02T00:00:00Z" },
  ];
  const groups = groupConversations(conversations, "", now);
  assert.deepEqual(groups.map(({ label, items }) => [label, items.map(item => item.id)]), [
    ["今天", ["recent", "today"]], ["昨天", ["yesterday"]], ["更早", ["old"]],
  ]);
  assert.equal(conversations[0].id, "old");
});

test("title search uses current rows only and handles Chinese and Latin widths", () => {
  const conversations = [
    { id: "local", title: "贵阳 ABC 行程", created_at: "2026-12-04T16:08:00Z" },
    { id: "another", title: "酒店", created_at: "2026-12-04T16:09:00Z" },
  ];
  assert.deepEqual(groupConversations(conversations, "ａｂｃ ", now)
    .flatMap(group => group.items.map(item => item.id)), ["local"]);
  assert.deepEqual(groupConversations(conversations, "北京", now), []);
});

test("blank titles use the first user message without overwriting saved titles", () => {
  const base = { id: "test", title: "", created_at: "2026-12-04T16:08:00Z",
    first_user_text: "  想去\n青岩古镇   看古建筑 " };
  assert.equal(conversationTitle(base), "想去 青岩古镇 看古建筑");
  assert.equal(conversationTitle({ ...base, title: "我改过的标题" }), "我改过的标题");
  assert.equal(conversationTitle({ ...base, first_user_text: "" }), "新对话");
  assert.equal(Array.from(conversationTitle({ ...base, first_user_text: "贵".repeat(50) })).length, 33);
});