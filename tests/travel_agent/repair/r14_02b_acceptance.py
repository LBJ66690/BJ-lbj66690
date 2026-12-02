"""Real Chrome and HTTP acceptance for map selection using the Windows launcher."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import time

from playwright.sync_api import expect, sync_playwright

from r14_02a_acceptance import CHROME, ROOT, launch_args, new_context, open_form, ready, register


def catalog_point(options, point_id, system="WGS84"):
    row = next(item for item in options["places"] if item["id"] == point_id)
    coords = row["coordinates"]
    if system != coords["system"]:
        coords = coords["cross_check"]
    assert coords["system"] == system
    return dict(point_id=point_id, label=row["label"], address=row["address"],
                longitude=coords["longitude"], latitude=coords["latitude"],
                coordinate_system=system, source="catalog")


def create_conversation(page, api, headers):
    response = page.request.post(api + "/conversations", headers=headers, data={})
    assert response.status == 200, response.text()
    return api + "/conversations/" + response.json()["id"]


def selection_state(page, route):
    response = page.request.get(route + "/state")
    assert response.ok, response.text()
    return response.json()


def patch(page, route, data, headers, expected, status):
    request_headers = dict(headers)
    if expected is not None:
        request_headers["If-Match"] = expected
    response = page.request.patch(route + "/state/map-selection", headers=request_headers, data=data)
    assert response.status == status, (response.status, response.text()[:400])
    return response


def save(form, page, status=200):
    with page.expect_response(lambda response: response.request.method == "PATCH"
                              and response.url.endswith("/state/map-selection")) as event:
        form.get_by_role("button", name="保存地点").click()
    assert event.value.status == status, event.value.text()
    if status == 200:
        expect(form.locator(".map-save-status")).to_contain_text("地点已保存")
        return event.value.json()


def pair(form, origin="", destination=""):
    expect(form.locator('[name="origin"]')).to_have_value(origin)
    expect(form.locator('[name="destination"]')).to_have_value(destination)


def close_map(form):
    form.get_by_role("button", name="返回聊天").click()
    expect(form).to_have_count(0)


def reload_form(page, conversation):
    page.reload()
    page.wait_for_function("(id) => window.currentConversationId?.() === id", arg=conversation.rsplit("/", 1)[1])
    if page.url.endswith("/map-workspace"):
        form = page.locator("#map-workbench dialog[open] .map-form")
        expect(form.locator("[name=origin]")).to_be_visible()
        return form
    return open_form(page, "map")


def acceptance(browser, base, data):
    api = base + "/api/v2"
    ctx = new_context(browser, base)
    page = ctx.new_page()
    writes, js_errors, totals = [], [], {}
    page.on("pageerror", lambda error: js_errors.append(str(error)))
    page.on("request", lambda request: writes.append(request.url) if request.method == "PATCH" else None)
    headers = register(page, base)
    with page.expect_response(lambda response: response.request.method == "POST"
                              and response.url.endswith("/conversations")) as event:
        page.locator("#new-chat").click()
    route = api + "/conversations/" + event.value.json()["id"]
    options = page.request.get(api + "/chat/task-options").json()
    station = catalog_point(options, "guiyang-north")
    pavilion = catalog_point(options, "jiaxiu-entry")
    gate = catalog_point(options, "qingyan-north-gate", "GCJ02")
    blank = {"origin": None, "destination": None}
    value = {"origin": station, "destination": pavilion}
    first = selection_state(page, route)
    assert first["version"] == 0 and first["map_selection"]["version"] == 0
    form = open_form(page, "map")
    expect(form.locator(".map-status")).to_contain_text("未配置高德网页地图")
    form.locator("#map-search").fill("贵阳北站")
    form.locator('.map-place[data-place-id="guiyang-north"]').click()
    form.get_by_role("button", name="设为起点").click()
    form.locator("#map-search").fill("")
    form.locator('.map-place[data-place-id="jiaxiu-entry"]').click()
    form.get_by_role("button", name="设为终点").click()
    assert not writes
    saved = save(form, page)
    assert (saved["version"], saved["map_selection"]["version"]) == (1, 1)
    for key, point in value.items():
        persisted = saved["map_selection"][key]
        assert persisted == {**point, "confirmed_at": saved["map_selection"]["updated_at"]}
    assert saved["map_selection"]["active_point_id"] == pavilion["point_id"]
    totals["chrome_select_and_save"] = 1

    close_map(form)
    form = open_form(page, "map")
    pair(form, station["point_id"], pavilion["point_id"])
    expect(form.locator(".map-detail")).to_contain_text(pavilion["label"])
    expect(form.locator(".map-address").first).to_contain_text("WGS84")
    expect(form.locator(".map-address").first).to_contain_text(station["address"])
    form.get_by_role("button", name="交换起终点").click()
    swapped = save(form, page)
    assert swapped["map_selection"]["origin"]["point_id"] == pavilion["point_id"]
    form = reload_form(page, route)
    pair(form, pavilion["point_id"], station["point_id"])
    form.get_by_role("button", name="清空选择").click()
    cleared = save(form, page)
    assert cleared["map_selection"]["origin"] is None and cleared["map_selection"]["destination"] is None
    form = reload_form(page, route)
    pair(form)
    assert len(writes) == 3
    totals["chrome_reopen_swap_clear_refresh"] = 1

    peer = ctx.new_page()
    peer.on("pageerror", lambda error: js_errors.append(str(error)))
    peer.goto(base + "/chat")
    peer.wait_for_function("(id) => window.currentConversationId?.() === id", arg=route.rsplit("/", 1)[1])
    second_form = open_form(peer, "map")
    form.locator('[name="origin"]').select_option(station["point_id"])
    second_form.locator('[name="destination"]').select_option(pavilion["point_id"])
    winner = save(form, page)
    save(second_form, peer, 409)
    pair(second_form, "", pavilion["point_id"])
    expect(second_form.locator(".map-save-status")).to_contain_text("其他页面已更新")
    assert selection_state(page, route)["map_selection"] == winner["map_selection"]
    second_form.get_by_role("button", name="重新加载地点").click()
    expect(second_form.get_by_role("button", name="保留草稿")).to_be_visible()
    second_form.get_by_role("button", name="保留草稿").click()
    pair(second_form, "", pavilion["point_id"])
    assert selection_state(page, route)["map_selection"] == winner["map_selection"]
    totals["chrome_stale_version_and_explicit_rebase"] = 1

    peer.route("**/state/map-selection", lambda route: route.abort(), times=1)
    second_form.get_by_role("button", name="保存地点").click()
    expect(second_form.locator(".map-save-status")).to_contain_text("保存失败")
    pair(second_form, "", pavilion["point_id"])
    close_map(second_form)
    second_form = open_form(peer, "map")
    expect(second_form.get_by_role("button", name="使用服务器记录")).to_be_visible()
    second_form.get_by_role("button", name="使用服务器记录").click()
    pair(second_form, station["point_id"], "")
    totals["chrome_failed_save_and_draft_choice"] = 1

    close_map(form)
    # Simulate a later catalog release removing a point while the server record survives.
    def remove_station(request):
        updated = {**options, "places": [row for row in options["places"] if row["id"] != station["point_id"]],
                   "map_places": [row for row in options["map_places"] if row["id"] != station["point_id"]]}
        request.fulfill(json=updated)
    page.route("**/chat/task-options", remove_station, times=1)
    form = open_form(page, "map")
    pair(form, station["point_id"], "")
    expect(form.locator(".map-address").first).to_contain_text("地点资料已更新")
    totals["chrome_missing_catalog_record"] = 1

    same_user = create_conversation(page, api, headers)
    assert selection_state(page, same_user)["map_selection"]["version"] == 0
    # Check strict contract rejects all attempts before a state row is written.
    patch(page, same_user, value, {"Origin": base}, '"0"', 403)
    patch(page, same_user, value, headers, None, 422)
    patch(page, same_user, value, headers, '0', 422)
    patch(page, same_user, value, headers, '"1"', 409)
    for fields in ({"longitude": 181}, {"latitude": -91}, {"point_id": "unknown"},
                   {"coordinate_system": "BD09"}, {"coordinate_system": "GCJ02"},
                   {"label": "改名"}, {"address": "改址"}, {"confirmed_at": "2026-01-01T00:00:00Z"},
                   {"source": "amap_poi"}):
        patch(page, same_user, {**value, "origin": {**station, **fields}}, headers, '"0"', 422)
    for packet in ({"origin": None}, {**value, "owner_id": "other"}, {**value, "updated_at": "now"},
                   {**value, "version": 0}, {**value, "destination": station}):
        patch(page, same_user, packet, headers, '"0"', 422)
    no_points = selection_state(page, same_user)
    assert no_points["version"] == 0
    totals["http_invalid_or_unversioned"] = 18

    mixed = {"origin": station, "destination": gate}
    mixed_saved = patch(page, same_user, mixed, headers, '"0"', 200).json()
    assert mixed_saved["map_selection"]["destination"] == {
        **gate, "confirmed_at": mixed_saved["map_selection"]["updated_at"]}
    patch(page, same_user, mixed, headers, '"0"', 409)
    assert selection_state(page, route)["map_selection"] == winner["map_selection"]
    assert selection_state(page, same_user)["map_selection"] == mixed_saved["map_selection"]
    totals["http_crs_and_same_account_isolation"] = 1

    outsider = new_context(browser, base)
    guest = outsider.new_page()
    guest_headers = register(guest, base)
    assert guest.request.get(route + "/state").status == 404
    patch(guest, route, blank, guest_headers, '"4"', 404)
    assert selection_state(page, route)["map_selection"] == winner["map_selection"]
    totals["http_cross_account"] = 2
    second_form.locator('[name="destination"]').select_option(pavilion["point_id"])
    close_map(second_form)
    peer.locator("#logout").click()
    expect(peer.locator("#auth-login")).to_be_visible()
    register(peer, base)
    switched = open_form(peer, "map")
    pair(switched)
    expect(switched.get_by_role("button", name="保留草稿")).not_to_be_visible()
    totals["chrome_account_switch_does_not_restore_another_draft"] = 1

    with closing(sqlite3.connect((data / "travel.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 4
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        for path, receipt in ((route, winner), (same_user, mixed_saved)):
            version, raw = db.execute("SELECT version,state_json FROM conversation_state WHERE conversation_id=?",
                                      (path.rsplit("/", 1)[1],)).fetchone()
            saved_state = json.loads(raw)
            assert (version, saved_state["map_selection"]) == (receipt["version"], receipt["map_selection"])
            assert saved_state["slots"] == {}
        for table in ("runs", "run_events", "messages", "trips", "trip_versions", "taxi_choice_contexts"):
            assert db.execute("SELECT count(*) FROM " + table).fetchone()[0] == 0
    totals["sqlite_v4_integrity_and_no_execution"] = 1
    assert not js_errors, js_errors
    outsider.close()
    ctx.close()
    return totals


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--chrome", type=Path, default=CHROME)
    args = parser.parse_args()
    started = time.monotonic()
    env = {**os.environ, **dict.fromkeys((
        "MAAS_API_KEY", "RADEON_API_KEY", "VARIFLIGHT_API_KEY", "ANYSEARCH_API_KEY", "AMAP_KEY",
        "ROLLINGGO_HOTEL_API_KEY", "AMAP_JSAPI_KEY", "AMAP_JSAPI_SECRET",
        "TRAVEL_M07_RAIL_ENTRY", "TRAVEL_12306_MCP_ENTRY"), " "),
        "TRAVEL_MODEL_PROVIDER": "modelarts", "TRAVEL_M07_FLIGHTS": "0",
        "TRAVEL_M08_HOTEL": "0", "TRAVEL_M08_AMAP": "0", "TRAVEL_M08_FOOD": "0"}
    with TemporaryDirectory(prefix="guizhou-r14-02b-") as directory:
        data = Path(directory)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        base = "http://127.0.0.1:" + str(port)
        with (data / "service.log").open("w+b") as log:
            service = subprocess.Popen(launch_args("start-local.ps1", data, port), cwd=ROOT, env=env,
                                       stdout=log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                ready(base, service)
                with sync_playwright() as driver:
                    browser = driver.chromium.launch(executable_path=str(args.chrome))
                    print("Chrome", browser.version, flush=True)
                    totals = acceptance(browser, base, data)
                    browser.close()
            finally:
                stop = subprocess.run(launch_args("stop-local.ps1", data, port), cwd=ROOT, env=env,
                                      capture_output=True, timeout=30)
                service.wait(timeout=25)
                print("start-local", service.returncode, "stop-local", stop.returncode, flush=True)
                assert stop.returncode == service.returncode == 0
    print(json.dumps({"status": "PASS", "checks": sum(totals.values()), "groups": totals,
                      "elapsed_s": round(time.monotonic() - started, 3), "external_calls": 0}))


if __name__ == "__main__":
    main()
