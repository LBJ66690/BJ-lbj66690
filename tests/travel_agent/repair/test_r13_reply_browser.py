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
  if (body.closest("article").querySelectorAll(".candidate-options li").length !== 2) {
    throw Error("option metadata missing");
  }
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

CHOICE_CHECK = r"""
(async () => {
  const owner = {id:"a", title:"找到地点", created_at:"2026-12-03T00:00:00Z"};
  const other = {...owner, id:"b", title:"另一趟旅行"};
  const complete = {run_id:"next", state:"completed", result:{assistant_text:"已说明两个地点的区别。", result:{kind:"answer"}}};
  const prose = "两处地点的名称相同。请核对所在地区，再选出发地点。";
  const options = [{id:"east", label:"游客中心", region:"东区"}, {id:"west", label:"游客中心", region:"西区"}];
  const expiry = "2099-01-01T00:00:00Z";
  const choices = {kind:"candidate_choices", task:"place_name", options, expires_at:expiry};
  const result = {state:"needs_input", result:{assistant_text:prose, result:choices}};
  const active = {...result, run_id:"latest"};
  const previous = {...result, run_id:"previous"};
  const waiting = {task:"place_name", run_id:"latest", options, expires_at:expiry, status:"waiting"};
  let snapshot = {slots:{}, version:17, waiting_choice:waiting};
  const posts = [];
  state.conversations = [owner, other];
  window.fetch = async (path, request) => {
    if (request.method === "POST") {
      posts.push({path, body:JSON.parse(request.body), version:request.headers["If-Match"]});
      if (posts.length === 1) throw Error("simulated lost response");
      return new Response(JSON.stringify({run_id:"selected"}));
    }
    const isOwner = path.includes("/a/");
    let data;
    if (path.endsWith("/state")) data = isOwner ? snapshot : {slots:{}, version:17};
    else if (path.includes("/runs?")) data = {items:isOwner ? [complete, active, previous] : []};
    else if (path.includes("/messages?")) data = {items:[]};
    else throw Error("unexpected request " + path);
    return new Response(JSON.stringify(data));
  };
  connect = () => {};
  const load = () => selectConversation(owner.id);
  const option = (run, id) => log.querySelector(`[data-run-id="${run}"] [data-candidate-id="${id}"]`);
  const check = (condition, reason) => { if (!condition) throw Error(reason); };

  await load();
  const stale = option("previous", "west");
  const detached = option("latest", "west");
  check(detached && stale, "structured controls missing when prose contains no numbered options");
  check(!detached.disabled && stale.disabled, "only current scoped choice must be active");
  check(detached.textContent.includes("西区"), "duplicate label lacks a location qualifier");
  check(detached.closest("article").querySelector(".msg-body").textContent === prose, "server text changed");

  await selectConversation(other.id);
  detached.click();
  check(posts.length === 0, "detached control submitted in another conversation");
  await load();
  const ready = option("latest", "west");
  check(ready && !ready.disabled, "pending choice did not restore from history and state");
  const draft = {trip_id:"pending-trip", revision:3};
  state.pendingTripRef = draft;
  ready.click();
  await new Promise(resolve => setTimeout(resolve, 0));
  const [first] = posts;
  check(first?.path === "/api/v2/conversations/a/messages", "control sent the wrong conversation");
  check(first?.version === '"17"', "control omitted the current conversation version");
  check(first?.body?.entry_point === "controlled_action", "control was treated as free text");
  check(first.body.choice_action?.run_id === "latest" && first.body.choice_action?.candidate_id === "west",
    "control did not send the exact candidate and source run");
  check(!first.body.trip_ref, "choice picked up an unrelated trip draft");
  $("retry-slot").querySelector("button").click();
  await new Promise(resolve => setTimeout(resolve, 0));
  check(posts.length === 2 && JSON.stringify(posts[0]) === JSON.stringify(posts[1]),
    "retry changed the scope, version, or request identity");
  check(state.pendingTripRef === draft, "choice submission consumed an unrelated trip draft");
  check(ready.disabled, "choice remained active during submission");
  snapshot = {...snapshot, version:19, waiting_choice:{...waiting, status:"consumed", selected_id:"west"}};
  await load();
  check(option("latest", "west").disabled, "consumed choice was re-enabled on reload");
  snapshot = {...snapshot, waiting_choice:{...waiting, expires_at:"2000-01-01T00:00:00Z"}};
  await load();
  check(option("latest", "west").disabled, "expired choice was re-enabled on reload");
  check(posts.length === 2, "an unavailable choice sent another request");
  finishRun("picked", "completed", {assistant_text:"已选中游客中心。", result:{kind:"place_selection"}}, false);
  const picked = log.querySelector('[data-run-id="picked"]');
  check(!Array.from(picked.querySelectorAll("button")).some(button => button.textContent === "重新生成"),
    "a consumed choice exposed a replay action");
  document.documentElement.dataset.result = "choice-dom-pass";
})().catch(error => { document.documentElement.dataset.error = error.message; });
"""


class BrowserDelivery(unittest.TestCase):
    def test_live_and_replayed_bodies_match_api_text(self):
        self._check_browser(CHECK, "composer-dom-pass")

    def test_replayed_candidate_buttons_submit_scoped_identity(self):
        self._check_browser(CHOICE_CHECK, "choice-dom-pass")

    def _check_browser(self, checks, expected):
        browser = os.environ.get("TRAVEL_TEST_CHROMIUM") or shutil.which("chromium") or shutil.which("google-chrome")
        if not browser:
            self.skipTest("set TRAVEL_TEST_CHROMIUM to an installed Chromium executable")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            html = (ROOT / "frontend/chat/index.html").read_text(encoding="utf8")
            html = html.replace('src="/static/chat.js"', 'src="chat.js"')
            js = (ROOT / "frontend/chat/chat.js").read_text(encoding="utf8")
            self.assertTrue(js.rstrip().endswith("boot();"))
            (folder / "chat.js").write_text(js.rstrip().removesuffix("boot();") + checks, encoding="utf8")
            page = folder / "index.html"
            page.write_text(html, encoding="utf8")
            proc = subprocess.run([browser, "--headless", "--disable-gpu", "--disable-background-networking",
                                   "--no-first-run", "--virtual-time-budget=1000",
                                   f"--user-data-dir={folder / 'profile'}", "--dump-dom",
                                   page.as_uri()], capture_output=True, timeout=45)
            self.assertEqual(proc.returncode, 0, proc.stderr[-1000:])
            html_tag = next((line for line in proc.stdout.splitlines() if line.startswith(b"<html")), b"")
            self.assertIn(f'data-result="{expected}"'.encode(), html_tag)
