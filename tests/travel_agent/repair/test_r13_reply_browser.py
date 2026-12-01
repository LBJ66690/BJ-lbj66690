"""Render the real chat DOM in an installed headless Chromium, with no network backend."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
CHECK = r"""
const expected = "贵阳的天气已经查到。\n\n先确认上车点：1）东广场；2）西广场。你选哪一项？";
const payload = {assistant_text: expected, uncertainties: ["unverified_stay_total"],
  result: {kind: "candidate_choices", options: [{id:"a",label:"东广场"},{id:"b",label:"西广场"}]}};
function checkBody() {
  const body = log.querySelector(".msg-body");
  if (body.textContent !== expected) throw Error("server text changed");
  if (body.querySelectorAll("li").length !== 2) throw Error("option metadata missing");
  if (log.textContent.includes("unverified_stay_total")) throw Error("diagnostic shown");
}
finishRun("test", "needs_input", payload);
checkBody();
log.replaceChildren();
renderHistory([{role:"assistant",content:"旧消息"}],[{run_id:"test",state:"needs_input",result:payload}]);
refreshChoicePrompts();
checkBody();
if (!log.textContent.includes("已结束")) throw Error("missing expired state");
log.replaceChildren();
const plain = "先看你最在意的条件。\n\n如果要少走路，可以先看接驳。";
finishRun("plain", "completed", {assistant_text: plain, result: {kind:"answer"}});
if (log.querySelector(".msg-body").textContent !== plain) throw Error("paragraph mismatch");
// Two dates and two rooms with the same published hotel name must keep independent targets.
const results = ["query-date-a", "query-date-b"].flatMap((query_id) =>
  ["room-a", "room-b"].map(candidate_id => ({query_id, candidate_id})));
const sent = [];
submit = (_text, _id, options) => sent.push(options.resultAction);
state.selectedCandidate = results[3];
for (const target of results) {
  const card = taskResultCard({title:"同名住宿", fields:[], candidate_id:target.candidate_id}, target);
  const select = card.querySelector("[aria-pressed]");
  if (select.getAttribute("aria-pressed") !== String(target === results[3])) throw Error("wrong restored hotel");
  select.click();
  if (sent.at(-1).query_id !== target.query_id || sent.at(-1).candidate_id !== target.candidate_id) {
    throw Error("same label must not determine candidate identity");
  }
}
document.documentElement.dataset.result = "composer-dom-pass";
"""


class BrowserDelivery(unittest.TestCase):
    def test_live_and_replayed_bodies_match_api_text(self):
        browser = os.environ.get("TRAVEL_TEST_CHROMIUM") or shutil.which("chromium") or shutil.which("google-chrome")
        if not browser:
            self.skipTest("set TRAVEL_TEST_CHROMIUM to an installed Chromium executable")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            html = (ROOT / "frontend/chat/index.html").read_text(encoding="utf8")
            html = html.replace('src="/static/chat.js"', 'src="chat.js"')
            js = (ROOT / "frontend/chat/chat.js").read_text(encoding="utf8")
            self.assertTrue(js.rstrip().endswith("boot();"))
            (folder / "chat.js").write_text(js.rstrip().removesuffix("boot();") + CHECK, encoding="utf8")
            page = folder / "index.html"
            page.write_text(html, encoding="utf8")
            proc = subprocess.run([browser, "--headless", "--disable-gpu", "--disable-background-networking",
                                   "--no-first-run", f"--user-data-dir={folder / 'profile'}", "--dump-dom",
                                   page.as_uri()], capture_output=True, timeout=45)
            self.assertEqual(proc.returncode, 0, proc.stderr[-1000:])
            self.assertIn(b'data-result="composer-dom-pass"', proc.stdout)
