import assert from "node:assert/strict";
import test from "node:test";
import { safeLink, shouldSendOnEnter, sameConversationRun } from "./chatBehavior.ts";

test("Enter sends only outside IME composition and modifier shortcuts", () => {
  assert.equal(shouldSendOnEnter({ key: "Enter" }, false), true);
  assert.equal(shouldSendOnEnter({ key: "Enter", shiftKey: true }, false), false);
  assert.equal(shouldSendOnEnter({ key: "Enter", keyCode: 229 }, false), false);
  assert.equal(shouldSendOnEnter({ key: "Enter", isComposing: true }, false), false);
  assert.equal(shouldSendOnEnter({ key: "Enter" }, true), false);
  assert.equal(shouldSendOnEnter({ key: "Enter", ctrlKey: true }, false), false);
});

test("Markdown URLs are absolute HTTP(S), with safe rel applied by the renderer", () => {
  assert.equal(safeLink("https://www.guiyang.gov.cn/open?q=guide"), "https://www.guiyang.gov.cn/open?q=guide");
  for (const value of ["javascript:alert(1)", "//example.com", "data:text/html,123",
                       "https://token@example.com/", "/api/v2/auth/logout", "https://example.com\\evil"]) {
    assert.equal(safeLink(value), undefined, value);
  }
});

test("turns from another conversation never enter the visible transcript", () => {
  const turn = { scope: { conversationId: "c1" } };
  assert.equal(sameConversationRun("c1", turn), turn);
  assert.equal(sameConversationRun("c2", turn), null);
  assert.equal(sameConversationRun(null, turn), null);
  assert.equal(sameConversationRun("c1", null), null);
});
