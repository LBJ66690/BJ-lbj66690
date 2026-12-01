import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

test("visitor controls retain manual actions without exposing the internal inventory", () => {
  const page = readFileSync(new URL("../../../frontend/chat/index.html", import.meta.url), "utf8");
  const chat = readFileSync(new URL("../../../frontend/chat/chat.js", import.meta.url), "utf8");
  assert.doesNotMatch(page, /id="(?:skill-inventory|mcp-inventory|mcp-services)"/);
  assert.doesNotMatch(chat, /api\("\/chat\/capabilities"\)/);
  const select = page.match(/<select id="manual-skill">([\s\S]*?)<\/select>/);
  assert.ok(select);
  assert.deepEqual([...select[1].matchAll(/<option value="([^"]*)">/g)].map(match => match[1]),
    ["", "weather", "itinerary", "export"]);
});
