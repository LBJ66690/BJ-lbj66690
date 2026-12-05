"""Itinerary case for the offline React workbench browser fixture."""

from datetime import datetime
import json
import re
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

MARKER = "行程专页离线验收"
SWITCH = "新开一趟旅行"
START = "2026-12-05"
END = "2026-12-06"


def timed_itinerary_turn(fixtures, messages, options):
    """Inject only model turns. Planner, timeline, writes, and exports stay real."""
    names = {row["function"]["name"] for row in options.get("tools") or []}
    last_user = next((row["content"] for row in reversed(messages) if row["role"] == "user"), "")
    if last_user == SWITCH and "apply_memory_patch" in names and not any(
            row.get("tool_call_id") == "ui-fixture-apply_memory_patch" for row in messages):
        marker = "下列范围由服务端绑定："
        scope, _ = json.JSONDecoder().raw_decode(messages[0]["content"].split(marker, 1)[1])
        return fixtures.tool("apply_memory_patch", {"base_version": scope["base_version"], "operations": [{
            "op": "start_trip", "source_message_id": scope["source_message_id"], "quote": SWITCH,
            "semantic_status": "explicit_statement",
        }]})
    if "propose_trip_draft" not in names or not any(
        MARKER in row["content"] for row in messages if row["role"] == "user" and isinstance(row["content"], str)
    ):
        return None
    return fixtures.tool("propose_trip_draft", {
        "destination": "贵阳", "start_date": START, "days": 2, "adults": 2,
        "day_plans": [
            {"day": 1, "window": {"start": "12:00", "end": "20:00"}, "activities": [
                {"type": "meal", "start": "12:00", "duration_min": 45},
                {"type": "rest", "start": "12:45", "duration_min": 90},
            ], "lodging": {"same_as_previous": False, "area_hint": "贵阳老城"}},
            {"day": 2, "window": {"start": "10:30", "end": "19:00"}, "activities": [
                {"type": "visit", "start": "11:10", "duration_min": 80, "poi_id": "qingyan", "transport": "walk"},
            ], "lodging": {"same_as_previous": True}},
        ],
    })


def exercise_itinerary(test, session, cid):
    from playwright.sync_api import expect

    page = session.page
    page.clock.set_fixed_time(datetime.fromisoformat("2026-12-04T10:00:00+08:00"))
    page.goto(session.base + f"/chat/react/c/{cid}/workbench/itinerary")
    workbench = page.get_by_role("region", name="行程规划", exact=True)
    expect(workbench.get_by_role("heading", name="行程规划")).to_be_visible()
    form = workbench.locator(".itinerary-condition-form")
    form.locator('[name="destination"]').fill("安顺")
    form.get_by_role("textbox", name="其他安排").fill("上一趟旅行的临时笔记")
    state_path = f"/conversations/{cid}/state"
    prior_scope = session.api("GET", state_path).get("trip_context_id", 1)
    session.seed(cid, SWITCH)
    test.assertNotEqual(session.api("GET", state_path)["trip_context_id"], prior_scope)
    form.get_by_role("button", name="请 Agent 规划").click()
    expect(workbench.get_by_role("alert")).to_contain_text("当前旅行已切换")
    expect(form.locator('[name="destination"]')).to_have_value("")
    expect(form.get_by_role("textbox", name="其他安排")).to_have_value("")
    test.assertEqual(len(session.api("GET", f"/conversations/{cid}/runs")["items"]), 1)

    form.locator('[name="destination"]').fill("贵阳")
    form.locator('[name="start_date"]').fill(START)
    form.locator('[name="days"]').fill("2")
    form.locator('[name="adults"]').fill("2")
    form.get_by_role("textbox", name="其他安排").fill(
        f"{MARKER}。12月6日18:00从贵阳北站返程的高铁已订，请锁定。午饭后休息，同一区域连住。"
    )
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(f"/conversations/{cid}/messages")) as sent:
        form.get_by_role("button", name="请 Agent 规划").click()
    request = sent.value.request.post_data_json
    test.assertEqual(request["form_patch"]["changes"], {
        "destination": "贵阳", "start_date": START, "days": 2, "adults": 2,
    })
    test.assertEqual(request["entry_point"], "chat")
    expect(workbench.get_by_role("heading", name="确认保存新行程")).to_be_visible(timeout=15000)
    initial_draft_id = parse_qs(urlsplit(page.url).query)["draft"][0]
    initial = session.api("GET", f"/drafts/{initial_draft_id}")["timeline"]["result"]
    test.assertEqual(initial["days"][0]["stops"], [])
    test.assertEqual(initial["locked_items"][0]["departure_at"][11:16], "18:00")
    expect(workbench.get_by_text("建议 12:45–14:15", exact=False)).to_be_visible()
    test.assertEqual(session.api("GET", "/trips")["items"], [])

    reopened_writes = []

    def record_writes(request):
        if request.method == "POST":
            reopened_writes.append(urlsplit(request.url).path)

    page.on("request", record_writes)
    workbench.get_by_role("link", name="返回聊天").click()
    expect(page.get_by_role("log", name="聊天记录")).to_be_visible()
    page.get_by_text("旅行工具", exact=True).click()
    page.get_by_role("navigation", name="旅行工具").get_by_role("link", name="行程规划", exact=True).click()
    expect(workbench.get_by_text("建议 12:45–14:15", exact=False)).to_be_visible()
    test.assertEqual(parse_qs(urlsplit(page.url).query)["draft"], [initial_draft_id])
    test.assertEqual(reopened_writes, [])
    page.remove_listener("request", record_writes)

    workbench.get_by_role("button", name=re.compile("第 2 天")).click()
    expect(workbench.get_by_text("与前一晚连住", exact=False)).to_be_visible()
    expect(workbench.get_by_text("已锁定 ·", exact=False)).to_contain_text("18:00")
    workbench.get_by_role("button", name="修改 青岩古镇").click()
    edit = workbench.get_by_role("region", name="行程局部修改")
    edit.get_by_label("到达时间").fill("11:30")
    edit.get_by_label("离开时间").fill("12:50")
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/drafts/" + initial_draft_id + "/edit")) as retimed:
        edit.get_by_role("button", name="预览时间修改").click()
    test.assertTrue(retimed.value.ok, retimed.value.text())
    changed = retimed.value.json()
    test.assertEqual(changed["timeline"]["result"]["days"][0], initial["days"][0])
    test.assertEqual(changed["timeline"]["result"]["locked_items"], initial["locked_items"])
    expect(workbench.get_by_text("11:10–12:30 → 11:30–12:50", exact=False)).to_be_visible()

    confirmation = workbench.get_by_role("region", name="确认保存行程")
    save = confirmation.get_by_role("button", name="确认并保存行程")
    expect(save).to_be_disabled()
    confirmation.get_by_role("checkbox").check()
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/api/v2/trips")) as confirmed:
        save.click()
    test.assertTrue(confirmed.value.ok, confirmed.value.text())
    payload = confirmed.value.request.post_data_json
    test.assertTrue(payload["confirmed"])
    test.assertEqual(payload["confirmation_token"], changed["confirmation_token"])
    test.assertEqual(payload["accepted_unknowns"], changed["unknowns"])
    trip = confirmed.value.json()
    path = "/trips/" + trip["trip_id"]
    test.assertEqual(trip["revision"], 1)
    expect(workbench.get_by_text("已保存 r1", exact=False)).to_be_visible()
    workbench.get_by_role("button", name=re.compile("第 2 天")).click()
    workbench.get_by_role("button", name="修改 青岩古镇").click()
    edit.get_by_label("到达时间").fill("11:40")
    edit.get_by_label("离开时间").fill("13:00")
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/patch/preview")) as previewed:
        edit.get_by_role("button", name="预览时间修改").click()
    test.assertTrue(previewed.value.ok, previewed.value.text())
    preview = previewed.value.json()["result"]
    test.assertEqual(preview["kind"], "patch_preview")
    test.assertEqual(preview["base_revision"], 1)
    request = previewed.value.request.post_data_json
    test.assertEqual(request["date"], END)
    test.assertEqual(request["stop_id"], trip["timeline"]["result"]["days"][1]["stops"][0]["stop_id"])
    test.assertEqual(session.api("GET", path)["revision"], 1)

    commit_attempts = []
    committed_requests = []

    def drop_commit(route):
        commit_attempts.append(route.request.post_data_json)
        if len(commit_attempts) == 2:
            committed = route.fetch()
            test.assertTrue(committed.ok, committed.text())
            committed_requests.append(committed.json())
        route.abort()

    commit_route = "**/api/v2" + path + "/patch/commit"
    page.route(commit_route, drop_commit)
    workbench.get_by_role("button", name="确认修改并保存").click()
    expect(workbench.get_by_role("button", name="查询本次保存状态")).to_be_visible()
    with page.expect_response(lambda r: "/patch/operations/" in r.url) as checked_before_retry:
        page.reload()
    test.assertEqual(checked_before_retry.value.json()["save_status"], "unknown_commit")
    test.assertEqual(len(commit_attempts), 1)
    expect(workbench.get_by_text("修改已保存为 r2。")).to_have_count(0)
    workbench.get_by_role("button", name="重试本次确认").click()
    expect(workbench.get_by_role("alert")).to_contain_text("保存状态待确认")
    with page.expect_response(lambda r: "/patch/operations/" in r.url) as reconciled:
        page.reload()
    test.assertEqual(len(commit_attempts), 2)
    test.assertEqual(len(committed_requests), 1)
    test.assertEqual(commit_attempts[0], commit_attempts[1])
    test.assertTrue(reconciled.value.url.endswith("/" + commit_attempts[0]["idempotency_key"]))
    test.assertEqual(reconciled.value.json()["revision"], 2)
    test.assertEqual(commit_attempts[0]["proposal_id"], preview["proposal_id"])
    test.assertEqual(commit_attempts[0]["base_revision"], 1)
    page.unroute(commit_route, drop_commit)

    expect(workbench.get_by_text("已保存 r2", exact=False)).to_be_visible()
    page.reload()
    expect(workbench.get_by_text("已保存 r2", exact=False)).to_be_visible()
    workbench.get_by_role("button", name=re.compile("第 2 天")).click()
    expect(workbench.get_by_text("11:40–13:00", exact=False)).to_be_visible()
    expect(workbench.get_by_text("与前一晚连住", exact=False)).to_be_visible()
    final = session.api("GET", path)["timeline"]["result"]
    test.assertEqual(final["days"][0], initial["days"][0])
    test.assertEqual(final["days"][1]["lodging_plan"], initial["days"][1]["lodging_plan"])
    test.assertEqual(final["locked_items"], initial["locked_items"])
    test.assertEqual(len(session.api("GET", "/trips")["items"]), 1)

    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(path + "/exports")) as output:
        workbench.get_by_role("button", name="导出 HTML").click()
    test.assertEqual(output.value.request.post_data_json, {"revision": 2, "format": "html"})
    test.assertEqual(output.value.json()["result"]["revision"], 2)
    with page.expect_download() as exported:
        workbench.get_by_role("link", name="下载路书 r2").click()
    html = exported.value.path().read_text(encoding="utf8")
    for text in ("11:40", "13:00", "12:45", "14:15", "与前一晚住同一家", "18:00"):
        test.assertIn(text, html)
    session.screenshot("v2-workbench-itinerary.png")
    page.set_viewport_size({"width": 390, "height": 844})
    test.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
    expect(workbench.get_by_role("button", name="导出 HTML")).to_be_visible()
    session.screenshot("v2-workbench-itinerary-phone.png")
