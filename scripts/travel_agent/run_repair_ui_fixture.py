"""Run the formal browser UI against an isolated, network-denied fixture service."""

import argparse
import asyncio
from datetime import datetime
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread, local
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
BROWSER_CHECKS = ROOT / "tests/travel_agent/repair/r12_ui_browser.py"
CLOCK = datetime.fromisoformat("2026-12-04T10:00:00+08:00")
DATE = "2026-12-05"
ORIGIN_HOST = "127.0.0.1"
DRIVER = ROOT / ".venv/Scripts/python.exe"
UI_CASES = ("composite", "clarification", "tool_failure", "cancel", "candidate",
            "itinerary", "revision", "export")


def install_audit(address, data, command, counts):
    state = local()
    original_pair = socket.socketpair
    allowed_command = Path(command[0]).resolve()

    def socketpair(*args, **kwargs):
        state.pair = True
        try:
            return original_pair(*args, **kwargs)
        finally:
            state.pair = False

    def deny(event, args):
        if event in {"socket.bind", "socket.connect"}:
            target = args[1]
            if ((getattr(state, "pair", False) and isinstance(target, tuple)
                 and target[0] in {ORIGIN_HOST, "::1"}) or target == address):
                return
        elif event == "subprocess.Popen":
            path, argv = args[:2]
            if (path and Path(path).resolve() == allowed_command
                    and (argv == subprocess.list2cmdline(command) or argv == command)):
                return
        elif event == "sqlite3.connect":
            if Path(args[0]).resolve().is_relative_to(data):
                return
        elif event == "open":
            if not isinstance(args[0], (str, bytes)):
                return
            if not re.fullmatch(r"\.env(?:\..+)?", Path(str(args[0])).name, re.I):
                return
            counts["dotenv_denials"] += 1
            raise FileNotFoundError("environment file unavailable in fixture")
        elif event not in {"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr",
                           "socket.getnameinfo", "socket.sendto", "socket.sendmsg", "os.system",
                           "os.startfile", "os.exec", "os.posix_spawn", "os.spawn", "os.fork"}:
            return
        counts["audit_denials"] += 1
        raise PermissionError("fixture isolation denied " + event)

    socket.socketpair = socketpair
    sys.addaudithook(deny)


class Fixtures:
    def __init__(self):
        self.mark = ""
        self.business = []
        self.weather = json.loads((ROOT / "tests/travel_agent/fixtures/m07/transport.json").read_bytes())["weather"]

    async def discover(self, service):
        names = {"open-meteo": ("weather_forecast",), "rollinggo": ("searchHotels", "getHotelDetail"),
                 "amap-taxi": ("get_taxi_service",), "osm": ("route",)}
        return [{"alias": name, "original_name": name, "service_id": service, "description": name,
                 "input_schema": {"type": "object"}} for name in names[service]]

    async def call(self, name, args):
        from backend.tools.registry import MCPRegistryError

        self.business.append({"tool": name, "check": self.mark})
        if name == "weather_forecast":
            if self.mark == "cancel":
                await asyncio.sleep(20)
            if self.mark == "fault":
                raise MCPRegistryError("empty")
            return {**self.weather, "daily": {**self.weather["daily"], "time": [args["start_date"]]}}
        if name == "searchHotels":
            return {"success": True, "hotelInformationList": [{"hotelId": 12, "name": "喷水池酒店",
                    "address": "贵阳市云岩区中华中路", "price": {"hasPrice": True, "lowestPrice": 240,
                                                             "currency": "CNY"}}]}
        if name == "getHotelDetail":
            return {"success": True, "hotelId": 12, "roomRatePlans": [{"roomName": "大床房", "averagePrice": 240,
                     "totalPrice": 240, "currency": "CNY", "cancelPolicy": "免费取消"}]}
        if name == "route":
            return {"profile": args["profile"], "distance_m": 1400, "duration_s": 900}
        if name == "get_taxi_service":
            if args["businessData"]:
                return {"entities": [{"cardScene": "amap_car_plan", "modelInput": {
                    "transportTypeInfoList": [{"transportTypeName": "经济", "minPrice": "50", "maxPrice": "80"}]}}]}
            return {"entities": [{"cardScene": "amap_car_point", "cardSubScene": "start_point",
                    "businessData": "fixture-token", "modelInput": {"points": [
                        {"name": "贵阳北站东广场"}, {"name": "贵阳北站西广场"}]}}]}
        raise AssertionError(f"unsupported fixture tool: {name}")

    @staticmethod
    def tool(name, args):
        return (200, {"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [
            {"id": "ui-fixture-" + name, "type": "function",
             "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}]}}]})

    async def turn(self, messages, **options):
        names = {spec["function"]["name"] for spec in options.get("tools") or ()}
        question = messages[-1]["content"]
        if "propose_trip_draft" in names:
            return self.tool("propose_trip_draft", {"destination": "贵阳", "start_date": DATE, "days": 2,
                "adults": 2, "children": 0, "plans": [["jiaxiulou"], ["qingyan"]], "origin_id": "guiyang-north"})
        if "choose_revision_candidate" in names:
            clocks = re.findall(r"\d\d:\d\d", json.loads(question)["question"])
            return self.tool("choose_revision_candidate",
                             {"action": "retime", "choice": None, "arrival": clocks[0], "departure": clocks[1]})
        users = [row["content"] for row in messages if row["role"] == "user"]
        question = next((text for text in reversed(users) if not text.startswith(
            ("未完成且可执行的目标", "把上一轮回答转换为此 JSON"))), "")
        self.mark = "cancel" if "慢查询" in question else "fault" if "甲秀楼" in question else "ordinary"
        read = [row for row in messages if row["role"] == "tool"]
        used = {row["tool_call_id"].removeprefix("ui-fixture-") for row in read}
        if options.get("tool_choice") != "none":
            calls = []
            if "offer_travel_form" in names:
                from backend.agent.chat_conditions import task_requests
                for kind, clause in task_requests(question)[0]:
                    if kind in used:
                        continue
                    status, response = self.tool("offer_travel_form", {"task_type": kind, "clause": clause})
                    response["choices"][0]["message"]["tool_calls"][0]["id"] = "ui-fixture-" + kind
                    return status, response
            if "天气" in question:
                calls.append(("weather_forecast", {"place": "甲秀楼" if self.mark == "fault" else "贵阳",
                                                    "date": DATE}))
            if "酒店" in question or "孩子8岁" in question:
                hotel = {"place_id": "guiyang", "check_in": DATE, "nights": 1, "adults": 2, "rooms": 1}
                if "孩子8岁" in question:
                    hotel.update(children=1, child_ages=[8])
                calls.append(("hotel_search", hotel))
            if "打车" in question:
                calls.append(("taxi_points", {"origin": "贵阳北站", "destination": "青岩古镇北门"}))
            for name, arguments in calls:
                if name in names and name not in used:
                    return self.tool(name, arguments)
        evidence = [obj["evidence_id"] for row in read if (obj := json.loads(row["content"])).get("evidence_id")]
        text = "以下为本轮工具核对结果。" if evidence else "贵州位于中国西南地区。"
        content = json.dumps({"kind": "answer", "text": text, "uncertainties": [], "evidence_ids": evidence},
                             ensure_ascii=False)
        return (200, {"choices": [{"finish_reason": "stop", "message": {"content": content}}]})

    async def startup(self, chat):
        chat.limits = {service: asyncio.Semaphore(1) for service in ("open-meteo", "rollinggo", "amap-taxi", "osm")}
        chat.registry = SimpleNamespace(discover=self.discover, call=self.call)
        chat.model = SimpleNamespace(turn=self.turn)
        chat.application.clock = lambda: CLOCK
        chat.candidate_store.clock = lambda: CLOCK
        return chat


def run(browser, driver, output):
    started = monotonic()
    checks = {name: {"status": "BLOCKED", "reason": "browser case not executed"} for name in UI_CASES}
    counters = {"audit_denials": 0, "dotenv_denials": 0}
    evidence = {"layer": "ui+fixture", "model_mode": "fixture", "tool_mode": "fault_injected",
                "browser": browser.name, "external_requests": 0, "model_http_requests": 0,
                "cases": checks, "clock": CLOCK.isoformat()}
    with TemporaryDirectory(prefix="travel-r12-ui-") as temp, socket.socket() as listener:
        workspace = Path(temp).resolve()
        listener.bind((ORIGIN_HOST, 0))
        listener.listen()
        address = listener.getsockname()
        cmd = [str(driver), "-B", str(BROWSER_CHECKS), f"http://{address[0]}:{address[1]}",
               str(browser), str(output)]
        install_audit(address, workspace, cmd, counters)
        sys.path.insert(0, str(ROOT))
        import uvicorn
        from backend.agent_service import ChatService
        from backend.app import create_service

        app = create_service(workspace, address[1], execute_structured_fixtures=True)
        fixtures = Fixtures()
        config = uvicorn.Config(app, lifespan="on", log_level="warning", loop="asyncio")
        server = uvicorn.Server(config)
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        with patch.object(ChatService, "__aenter__", lambda chat: fixtures.startup(chat)), \
             patch("backend.agent.dates._system_now", return_value=CLOCK), \
             patch("backend.agent.quotes.setting", return_value=None), \
             patch("backend.agent.planning_logistics.setting", return_value=None):
            thread.start()
            try:
                deadline = monotonic() + 12
                while not server.started and thread.is_alive() and monotonic() < deadline:
                    sleep(.04)
                if not server.started:
                    raise RuntimeError("fixture service failed to start")
                worker = subprocess.run(cmd, executable=str(driver), cwd=ROOT, encoding="utf8",
                                        errors="replace", capture_output=True, timeout=150)
                evidence["worker_exit_code"] = worker.returncode
                (output / "browser.log").write_text(worker.stdout + worker.stderr, encoding="utf8")
                if (output / "browser-cases.json").exists():
                    checks.update(json.loads((output / "browser-cases.json").read_bytes()))
            finally:
                server.should_exit = True
                thread.join(10)
        evidence["fixture_calls"] = fixtures.business
        evidence["service_stopped"] = not thread.is_alive()
    evidence["temporary_data_removed"] = not workspace.exists()
    evidence["isolation"] = counters
    evidence["elapsed_ms"] = round((monotonic() - started) * 1000)
    return evidence


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--browser", type=Path, default=Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"))
    parser.add_argument("--browser-python", type=Path, default=DRIVER)
    args = parser.parse_args()
    output = args.out.resolve() / uuid4().hex
    output.mkdir(parents=True)
    if not args.browser.is_file() or not args.browser_python.is_file():
        evidence = {"layer": "ui+fixture", "status": "BLOCKED", "reason": "missing local browser or driver",
                    "external_requests": 0, "model_http_requests": 0,
                    "cases": {name: {"status": "BLOCKED"} for name in UI_CASES}}
    else:
        try:
            evidence = run(args.browser.resolve(), args.browser_python.resolve(), output)
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            evidence = {"layer": "ui+fixture", "status": "BLOCKED", "reason": str(error),
                        "external_requests": 0, "model_http_requests": 0,
                        "cases": {name: {"status": "BLOCKED"} for name in UI_CASES}}
    if "status" not in evidence:
        statuses = {check["status"] for check in evidence["cases"].values()}
        if (statuses == {"PASS"} and evidence.get("worker_exit_code") == 0 and evidence["service_stopped"]
                and evidence["temporary_data_removed"] and not evidence["isolation"]["audit_denials"]):
            evidence["status"] = "PASS"
        else:
            evidence["status"] = "FAIL" if "FAIL" in statuses or statuses == {"PASS"} else "BLOCKED"
    (output / "summary.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf8")
    print(evidence["status"], output)
    return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[evidence["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
