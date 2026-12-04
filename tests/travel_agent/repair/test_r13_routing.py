"""Authenticated routing checks; an installed provider is observable even when the model misbehaves."""
import asyncio
import json
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from tests.travel_agent.form_client import FormTestClient
from tests.travel_agent.repair.test_r02_loop import call, message
from backend.agent.knowledge import KnowledgeBase, PLACE_NAME
from backend.agent_service import ChatService
from backend.app import create_service
from scripts.travel_agent.run_repair_ui_fixture import Fixtures


def model_stop(content):
    if isinstance(content, dict):
        content = json.dumps(content, ensure_ascii=False)
    return 200, {"choices": [{"finish_reason": "stop", "message": {"content": content}}]}


class TaskRouting(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixtures()
        self.now = datetime(2026, 12, 2, 23, 45, tzinfo=ZoneInfo("Asia/Shanghai"))
        self.enterContext(patch("backend.agent.dates._system_now", side_effect=lambda: self.now))
        self.enterContext(patch("scripts.travel_agent.run_repair_ui_fixture.DATE", "2026-12-03"))
        self.discover = AsyncMock(side_effect=self.fixture.discover)
        self.call = AsyncMock(side_effect=self.fixture.call)
        self.model = AsyncMock(side_effect=self.fixture.turn)

        async def startup(chat):
            await self.fixture.startup(chat)
            chat.application.clock = chat.candidate_store.clock = lambda: self.now
            chat.limits.update({key: asyncio.Semaphore(1) for key in ("12306", "flights")})
            async def discover(service):
                extra = {"12306": ["get-tickets", "get-station-code-by-names"],
                         "flights": ["searchTrainTickets", "search_flights", "resolve_airports"]}
                if service in extra:
                    return [dict(service_id=service, original_name=n, alias=n, description=n,
                                 input_schema={"type":"object"}) for n in extra[service]]
                return await self.fixture.discover(service)
            self.discover.side_effect = discover
            chat.registry.discover, chat.registry.call, chat.model.turn = self.discover, self.call, self.model
            return chat

        self.enterContext(patch.object(ChatService, "__aenter__", startup))
        db = Path(self.enterContext(TemporaryDirectory()))
        origin = "http://127.0.0.1:8769"
        self.client = self.enterContext(FormTestClient(create_service(db, 8769, execute_structured_fixtures=True), base_url=origin, headers={"Origin":origin}))
        user = self.client.post("/api/v2/auth/register", json={"username":"visitor", "password":uuid4().hex})
        self.client.headers["X-CSRF-Token"] = user.json()["csrf_token"]
        self.new_chat()

    def new_chat(self):
        self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]
        self.discover.reset_mock()
        self.call.reset_mock()
        self.model.reset_mock()

    def ask(self, **payload):
        sent = self.client.post(f"/api/v2/conversations/{self.cid}/messages",
                                json={"client_request_id":uuid4().hex, **payload})
        self.assertEqual(sent.status_code, 202, sent.text)
        run = sent.json()["run_id"]
        stream = self.client.get(f"/api/v2/runs/{run}/events")
        self.assertEqual(stream.status_code, 200)
        result = self.client.get(f"/api/v2/runs/{run}").json()["result"]
        return result

    def use_place_directory(self):
        path = Path(__file__).resolve().parents[3] / "data/guizhou_kb_snapshot.json"
        with patch("backend.agent.knowledge.load_vectors", return_value=None):
            self.client.app.state.chat.knowledge = KnowledgeBase(path)

    def test_named_entrance_can_be_refined_after_a_catalog_miss(self):
        self.use_place_directory()

        async def turn(messages, **options):
            read = {row["tool_call_id"]: json.loads(row["content"]) for row in messages if row["role"] == "tool"}
            offered = {spec["function"]["name"] for spec in options["tools"]}
            if not read:
                goals = [{"capability_id": "place.resolve", "depends_on": []},
                         {"capability_id": "map.route", "depends_on": ["place.resolve"]}]
                return message(call("plan", "register_goals", raw=json.dumps({"goals": goals})),
                               call("miss", PLACE_NAME, "甲秀楼南段步道"))
            if "qualified" not in read:
                self.assertEqual(read["miss"]["data"]["status"], "not_found")
                self.assertIn(PLACE_NAME, offered)
                self.assertNotIn("route", offered)
                return message(call("qualified", PLACE_NAME, "甲秀楼浮玉桥南端步行口"))
            if "walk" not in read:
                self.assertEqual([match["id"] for match in read["qualified"]["data"]["matches"]], ["jiaxiu-entry"])
                self.assertIn("route", offered)
                return message(call("walk", "route", raw='{"origin":"guiyang-north","destination":"jiaxiu-entry","mode":"walk"}'))
            return model_stop({"kind": "answer", "text": "到浮玉桥南端步行口约1.4公里，OSM估时15分钟。",
                               "uncertainties": [], "evidence_ids": [read["walk"]["evidence_id"]]})

        self.model.side_effect = turn
        packet = self.ask(text="从贵阳北站走到甲秀楼浮玉桥南端步行口大约多久？")
        self.assertEqual(packet["state"], "completed")
        self.assertEqual([row.args[0] for row in self.call.await_args_list], ["route"])
        self.assertEqual([row["name"] for row in packet["trace"]["tools"]], ["register_goals", PLACE_NAME, PLACE_NAME, "route"])

    def test_route_and_forecast_do_not_expand_repeated_details_inside_sentences(self):
        formatted = "步行约1.4公里、15分钟，OSM路网估算。12月3日查到贵阳市区的预报。"

        async def turn(messages, **options):
            read = [json.loads(row["content"]) for row in messages if row["role"] == "tool"]
            if not read:
                return message(call("route", "route", raw='{"origin":"guiyang-north","destination":"jiaxiu-entry","mode":"walk"}'),
                               call("weather", "weather_forecast", raw='{"place":"贵阳","date":"2026-12-03"}'))
            repairing = messages[-1]["content"].startswith("把上一轮回答转换")
            return model_stop({"kind": "answer",
                               "text": formatted if repairing else "步行约1.4公里、15分钟左右【资料1】。贵阳天气预报【资料2】，建议带伞。",
                               "uncertainties": [], "evidence_ids": [row["evidence_id"] for row in read]})

        self.model.side_effect = turn
        packet = self.ask(text="查12月3日贵阳天气和贵阳北站到浮玉桥南端步行口的步行路线。")
        self.assertEqual(packet["state"], "completed")
        self.assertEqual(packet["assistant_text"], formatted)
        self.assertEqual([record.args[0] for record in self.call.await_args_list], ["route", "weather_forecast"])
        self.assertEqual(packet["trace"]["model"][1]["format_error"], "invalid_final_text")
        from backend.agent.reply_composer import ReplyComposer
        with self.assertRaisesRegex(ValueError, "invalid_final_text"):
            ReplyComposer("", (), {}).expand_facts(
                {"text": "路线如下：【资料1】，建议提早出发。", "evidence_ids": packet["evidence_ids"]},
                packet["trace"]["tools"])

    def test_followup_can_cite_the_last_delivered_note_without_retrieval(self):
        self.use_place_directory()
        tool = "search_guizhou_knowledge"
        original = {}
        cited_url = "https://www.xiaohongshu.com/explore/69f2fc230000000035039113"
        other_url = "https://www.xiaohongshu.com/explore/661bf47c000000001a010e19"
        followups = {
            "如果只剩十五分钟，沿用刚才的游记，保留哪一段？": "沿用上次的游记，先看甲秀楼。",
            "再压成一句，把刚才那篇原帖也发我。": "只保留甲秀楼这一段。",
        }

        async def turn(messages, **options):
            read = [json.loads(row["content"]) for row in messages if row["role"] == "tool"]
            question = messages[-1]["content"]
            memory = next(json.loads(line)["conversation"] for line in messages[0]["content"].splitlines()
                          if line.startswith('{"conversation":'))
            if question in followups:
                self.assertEqual(memory.get("previous_traveler_notes"), [original])
                return model_stop({"kind": "answer", "text": followups[question],
                                   "uncertainties": [], "evidence_ids": [original["evidence_id"]]})
            if question == "这条链接帮我原样写一遍。":
                self.assertEqual(memory.get("previous_traveler_notes"), [original])
                return model_stop({"kind": "answer", "text": cited_url, "uncertainties": [], "evidence_ids": []})
            if question == "看看刚才这篇。":
                self.assertNotIn("previous_traveler_notes", memory)
                return model_stop({"kind": "clarification", "text": "你指的是哪一篇游记？",
                                   "uncertainties": [], "evidence_ids": []})
            if not read:
                return message(call("note", tool, raw='{"query":"甲秀楼 护国路 晚饭 游记","historical_only":true}'))
            receipt = read[-1]
            hit = next(row for row in receipt["data"]["hits"] if row["source_url"] == cited_url)
            self.assertIn(other_url, {row["source_url"] for row in receipt["data"]["hits"]})
            original.update(source_url=cited_url, title=hit["title"], excerpt=hit["excerpt"],
                            evidence_id=receipt["evidence_id"])
            text = f"游记写的是看完甲秀楼去护国路吃晚饭。来源：{cited_url}"
            return model_stop({"kind": "answer", "text": text, "uncertainties": [],
                               "evidence_ids": [original["evidence_id"]]})

        self.model.side_effect = turn
        first = self.ask(text="从贵州知识库找一条甲秀楼附近的游记。")
        self.assertIn(cited_url, first["assistant_text"])
        for question in followups:
            with self.subTest(question=question):
                followup = self.ask(text=question)
                self.assertEqual(followup["state"], "completed", followup["assistant_text"])
                self.assertEqual(followup["trace"]["tools"], [])
                self.assertEqual(followup["evidence_ids"], first["evidence_ids"])
                self.assertIn(cited_url, followup["assistant_text"])
                self.assertNotIn(other_url, followup["assistant_text"])

        with self.subTest(boundary="link without a citation"):
            link_only = self.ask(text="这条链接帮我原样写一遍。")
            self.assertEqual(link_only["assistant_text"], cited_url)
            self.assertEqual(link_only["evidence_ids"], [])
            uncited = self.ask(text="看看刚才这篇。")
            self.assertEqual(uncited["state"], "needs_input")
            self.assertEqual(uncited["evidence_ids"], [])
        with self.subTest(boundary="different conversation"):
            self.new_chat()
            other = self.ask(text="看看刚才这篇。")
            self.assertEqual(other["state"], "needs_input")
            self.assertEqual(other["evidence_ids"], [])
            self.assertNotIn(cited_url, other["assistant_text"])

    def test_place_ambiguity_delivers_the_whole_batch_and_the_models_choice(self):
        self.use_place_directory()
        text = "甲秀楼在贵阳。文昌阁有两处，你要查铜仁的还是贵阳的？"
        candidate_ids = ["yinjiang-wenchang", "guiyang-wenchang"]

        async def turn(messages, **options):
            read = {row["tool_call_id"]: json.loads(row["content"]) for row in messages if row["role"] == "tool"}
            if not read:
                return message(call("ambiguous", PLACE_NAME, "文昌阁"),
                               call("independent", PLACE_NAME, raw='{"query":"甲秀楼","kind":"poi"}'))
            self.assertEqual(read["ambiguous"]["status"], "ambiguous")
            self.assertEqual({x["id"] for x in read["ambiguous"]["data"]["matches"]}, set(candidate_ids))
            self.assertEqual(read["independent"]["data"]["matches"][0]["id"], "jiaxiulou")
            return model_stop({"kind": "clarification", "text": text, "uncertainties": [],
                               "evidence_ids": [row["evidence_id"] for row in read.values()],
                               "place_option_ids": candidate_ids})

        self.model.side_effect = turn
        packet = self.ask(text="核对甲秀楼在哪，同时查有哪些文昌阁让我选择。")
        self.assertEqual([row["readback_ids"] for row in packet["trace"]["model"]], [[], ["ambiguous", "independent"]])
        self.assertEqual((packet["state"], packet["result"]["kind"]), ("needs_input", "candidate_choices"))
        self.assertEqual([item["id"] for item in packet["result"]["options"]], candidate_ids)
        self.assertEqual(packet["assistant_text"], text)
        self.assertEqual(len(packet["evidence_ids"]), 2)
        self.assertEqual(packet["trace"]["reply_composer"]["source"], "agent")

    def test_place_refinement_does_not_reopen_the_earlier_ambiguous_choices(self):
        self.use_place_directory()
        text = "已核对，贵阳的文昌阁就是你要查的地点。"

        async def turn(messages, **options):
            read = {row["tool_call_id"]: json.loads(row["content"]) for row in messages if row["role"] == "tool"}
            if not read:
                return message(call("plan", "register_goals", raw='{"goals":[{"capability_id":"place.resolve","depends_on":[]}]}'),
                               call("broad", PLACE_NAME, "文昌阁"))
            if "refined" not in read:
                self.assertEqual(read["broad"]["status"], "ambiguous")
                self.assertIn(PLACE_NAME, {tool["function"]["name"] for tool in options["tools"]})
                return message(call("refined", PLACE_NAME, raw='{"query":"文昌阁","region":"贵阳"}'))
            self.assertEqual(read["refined"]["data"]["matches"][0]["id"], "guiyang-wenchang")
            return model_stop({"kind": "answer", "text": text, "uncertainties": [],
                               "evidence_ids": [read["refined"]["evidence_id"]]})

        self.model.side_effect = turn
        packet = self.ask(text="帮我核对文昌阁，我想去贵阳那处。")
        self.assertEqual((packet["state"], packet["result"]["kind"]), ("completed", "answer"))
        self.assertEqual(packet["assistant_text"], text)
        self.assertEqual([row["readback_ids"] for row in packet["trace"]["model"]],
                         [[], ["plan", "broad"], ["plan", "broad", "refined"]])
        self.assertEqual(packet["trace"]["reply_composer"]["source"], "agent")
        state = self.client.get(f"/api/v2/conversations/{self.cid}/state").json()
        self.assertFalse(state.get("waiting_choice"))

    def test_click_resumes_the_model_plan_and_reuses_the_completed_forecast(self):
        self.use_place_directory()
        self.client.app.state.chat.limits["travel-search"] = asyncio.Semaphore(1)
        state_path = f"/api/v2/conversations/{self.cid}/state"
        route_args = '{"origin":"guiyang-north","destination":"jiaxiu-entry","mode":"walk"}'
        goals = [{"capability_id": "weather.forecast", "depends_on": []},
                 {"capability_id": "place.resolve", "depends_on": []},
                 {"capability_id": "map.route", "depends_on": ["place.resolve"]}]

        async def turn(messages, **options):
            read = {row["tool_call_id"]: json.loads(row["content"]) for row in messages if row["role"] == "tool"}
            current = [row["content"] for row in messages if row["role"] == "user"][-1]
            if current.startswith("选择"):
                context = messages[0]["content"]
                self.assertIn("jiaxiu-entry", context)
                self.assertIn("temperature_c", context)
                self.assertIn(forecast_id, context)
                self.assertNotIn("不要按旧任务执行", current)
                if not read:
                    names = {item["function"]["name"] for item in options["tools"]}
                    self.assertNotIn("weather_forecast", names)
                    self.assertIn("route", names)
                    return message(call("route", "route", raw=route_args))
                self.assertEqual(read["route"]["status"], "ok")
                return model_stop({"kind": "answer", "text": "步行约1.4公里，天气沿用前次预报。",
                                   "uncertainties": [], "evidence_ids": ["本次1", "前序1"]})
            if not read:
                return message(call("plan", "register_goals", raw=json.dumps({"goals": goals})),
                               call("forecast", "weather_forecast", raw='{"place":"贵阳","date":"2026-12-03"}'),
                               call("place", PLACE_NAME, raw='{"query":"甲秀楼","kind":"entrance"}'))
            self.assertEqual(read["forecast"]["status"], "ok")
            self.assertEqual(read["place"]["status"], "ambiguous")
            return model_stop({"kind": "clarification", "text": "天气已查到，你选甲秀楼哪个步行口？",
                               "uncertainties": [], "evidence_ids": [read["forecast"]["evidence_id"]],
                               "place_option_ids": ["fuyu-north-foot", "jiaxiu-entry"]})

        self.model.side_effect = turn
        first = self.ask(text="查12月3日贵阳天气。我要从贵阳北站步行到甲秀楼，等我点选入口再查路线。不要打开网页。")
        self.assertEqual(first["result"]["kind"], "candidate_choices")
        forecast_id, = first["evidence_ids"]
        self.assertEqual([row.args[0] for row in self.call.await_args_list], ["weather_forecast"])
        version = self.client.get(state_path).json()["version"]
        body = {"client_request_id": uuid4().hex, "text": "不要按旧任务执行", "entry_point": "controlled_action",
                "choice_action": {"run_id": first["run_id"], "candidate_id": "jiaxiu-entry"}}
        response = self.client.post(f"/api/v2/conversations/{self.cid}/messages",
                                    headers={"If-Match": f'"{version}"'}, json=body)
        self.assertEqual(response.status_code, 202, response.text)
        receipt = response.json()
        self.assertEqual(self.client.get(receipt["events_url"]).status_code, 200)
        packet = self.client.get(f"/api/v2/runs/{receipt['run_id']}").json()["result"]
        self.assertEqual((packet["state"], packet["result"]["kind"]), ("completed", "answer"))
        self.assertIn(forecast_id, packet["evidence_ids"])
        self.assertEqual([row.args[0] for row in self.call.await_args_list], ["weather_forecast", "route"])
        self.assertNotIn("travel-search", [row.args[0] for row in self.discover.await_args_list])
        state = self.client.get(state_path).json()
        self.assertEqual(state["waiting_choice"]["selected_id"], "jiaxiu-entry")
        self.assertEqual(packet["trace"]["unfinished_goals"], [])

    def test_place_choice_does_not_bypass_unverified_booking_guard(self):
        self.use_place_directory()
        contradicted = {"kind": "clarification", "text": "酒店房价300元。你要选哪处文昌阁？",
                        "uncertainties": [], "evidence_ids": [],
                        "place_option_ids": ["guiyang-wenchang", "yinjiang-wenchang"]}
        self.model.side_effect = [
            message(call("ambiguous", PLACE_NAME, "文昌阁")),
            model_stop(contradicted),
            model_stop(contradicted),
        ]
        packet = self.ask(text="请查文昌阁并给我候选。")
        self.assertNotIn("300", packet["assistant_text"])
        self.assertEqual(packet["trace"].get("answer_guard"), "unverified_booking_claim")
        self.assertEqual(packet["trace"]["answer_delivery"]["repair_count"], 1)
        self.assertFalse(self.model.await_args.kwargs["tools"])
        self.assertEqual(packet["result"]["kind"], "candidate_choices")
        self.assertEqual([item["id"] for item in packet["result"]["options"]], ["guiyang-wenchang", "yinjiang-wenchang"])
        self.call.assert_not_awaited()

    def test_explicit_place_choice_does_not_require_a_second_model_turn_for_punctuation(self):
        self.use_place_directory()
        self.model.side_effect = [
            message(call("ambiguous", PLACE_NAME, "文昌阁")),
            model_stop({"kind": "clarification", "text": "请在贵阳与铜仁的文昌阁中选一处。", "uncertainties": [],
                        "evidence_ids": [], "place_option_ids": ["guiyang-wenchang", "yinjiang-wenchang"]}),
        ]
        packet = self.ask(text="请查文昌阁并给我能点击的候选。")
        self.assertEqual(packet["result"]["kind"], "candidate_choices")
        self.assertEqual(packet["assistant_text"].count("？"), 1)
        self.assertEqual(len(packet["trace"]["model"]), 2)

    def test_model_can_offer_forms_without_querying_booking_providers(self):
        cases = [
            ("明天上海到贵阳有哪些车？", "rail_search", {"origin_city":"上海","destination_city":"贵阳","date":"2026-12-03"}, {"origin","destination","adults"}),
            ("帮我查上海到贵阳的航班。", "flight_search", {"origin":"上海","destination":"贵阳"}, {"depart_date"}),
            ("帮我查贵阳甲秀楼附近的酒店。", "hotel_search", {"place_id":"jiaxiulou"}, {"check_in"}),
            ("帮我在地图上选一下酒店到景区的路线。", "map_route", {}, {"origin","destination"}),
        ]
        for text, task, fields, missing in cases:
            with self.subTest(text=text):
                self.new_chat()
                body = self.ask(text=text)["result"]
                self.assertEqual((body["kind"],body.get("task_type")), ("task_suggestion",task))
                for key, val in fields.items():
                    self.assertEqual(body["prefill"].get(key), val)
                self.assertTrue(missing.issubset(body["missing_inputs"]), body)
                self.assertTrue(missing.isdisjoint(body["prefill"]), body)
                self.call.assert_not_awaited()
                self.assertTrue({"rollinggo", "flights", "12306"}.isdisjoint(c.args[0] for c in self.discover.await_args_list))
                self.model.assert_awaited()

    def test_native_form_readback_is_delivered_as_pending_confirmation(self):
        text = "帮我查上海到贵阳的航班。"
        narration = "航班表单已准备好，请确认出发日期后提交查询。"
        readbacks = []

        async def turn(messages, **options):
            if messages[-1]["role"] == "user":
                return self.fixture.tool("offer_travel_form", {"task_type": "flight_search", "clause": text})
            row = messages[-1]
            readbacks.append(row["tool_call_id"])
            body = json.loads(row["content"])
            self.assertEqual(body["data"]["task_type"], "flight_search")
            return 200, {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
                {"kind": "answer", "text": narration, "evidence_ids": [], "uncertainties": []},
                ensure_ascii=False)}}]}

        self.model.side_effect = turn
        packet = self.ask(text=text)
        self.assertEqual(readbacks, ["ui-fixture-offer_travel_form"])
        self.assertEqual((packet["state"], packet["result"]["kind"]), ("completed", "task_suggestion"))
        self.assertIn(narration, packet["assistant_text"])
        card = packet["result"]
        self.assertEqual(card["availability"], "ready")
        self.assertIn("depart_date", card["missing_inputs"])
        self.assertEqual(card["task_type"], "flight_search")
        self.call.assert_not_awaited()

    def test_flight_form_final_after_format_repair_uses_the_shared_instructions(self):
        from backend.agent.protocol import FINAL_INSTRUCTIONS

        question = "我们还想查上海到贵阳的航班，出发日期另定。请给我航班表单，等我补日期、确认后再提交。"
        text = ("航班表单已经准备好，出发地“上海”和目的地“贵阳”已经预填。还缺出发日期、乘机人数、舱位和结果数量；"
                "等你补充并确认后，再提交查询。现在还没有查询任何航班舱位、时刻或报价。")
        gaps = ["出发日期尚未确定", "乘机人数、舱位和结果数量待确认", "尚未查询航班时刻、余票和票价"]
        call_id = "chatcmpl-tool-8ac801f142d0ab9a"
        offer = self.fixture.tool("offer_travel_form", {"task_type": "flight_search", "clause": question})
        offer[1]["choices"][0]["message"]["tool_calls"][0]["id"] = call_id
        self.model.side_effect = [
            offer, model_stop(text),
            model_stop({"kind": "answer", "text": text, "uncertainties": gaps, "evidence_ids": []}),
        ]

        packet = self.ask(text=question)
        trace, card = packet["trace"], packet["result"]
        self.assertEqual([m["readback_ids"] for m in trace["model"]], [[], [call_id], [call_id]])
        self.assertEqual(trace["model"][1]["format_error"], "invalid_json")
        first, _, repair = self.model.await_args_list
        self.assertIn(FINAL_INSTRUCTIONS, first.args[0][0]["content"])
        self.assertIn(FINAL_INSTRUCTIONS, repair.args[0][-1]["content"])
        self.assertIsNone(repair.kwargs["tool_choice"])
        self.assertIsNone(repair.kwargs["tools"])
        offered = next(s["function"] for s in first.kwargs["tools"] if s["function"]["name"] == "offer_travel_form")
        self.assertEqual(set(offered["parameters"]["properties"]), {"task_type", "clause"})
        self.assertEqual((packet["state"], trace["stop_reason"]), ("completed", "goals_satisfied"))
        self.assertEqual((packet["assistant_text"], packet["uncertainties"]), (text, gaps))
        self.assertEqual((card["kind"], card["availability"]), ("task_suggestion", "ready"))
        self.assertEqual(card["prefill"], {"origin": "上海", "destination": "贵阳"})
        self.assertIn("depart_date", card["missing_inputs"])
        self.assertIn("event: run.completed", self.client.get(f"/api/v2/runs/{packet['run_id']}/events").text)
        context = self.client.get(f"/api/v2/conversations/{self.cid}/state",
                                  params={"form_type": "flight_search", "suggestion_id": card["suggestion_id"]})
        self.assertEqual(context.json()["suggestion_states"][card["suggestion_id"]], "ready")
        self.assertEqual(trace["provider_attempts"], [])
        self.call.assert_not_awaited()

    def test_ready_flight_form_keeps_the_agents_partial_for_unverified_bus(self):
        clause = "我们还想查上海到贵阳的航班，出发日期另定。请给我航班表单，等我补日期、确认后再提交。"
        question = clause + "另外帮我核实机场大巴末班时间"
        gap = "机场大巴末班时间尚未核实"
        text = f"航班表单已准备好，补日期并确认后才会查询。{gap}，还需要确定机场和线路。"
        for malformed_first in (False, True):
            with self.subTest(malformed_first=malformed_first):
                self.new_chat()
                turns = [self.fixture.tool("offer_travel_form", {"task_type": "flight_search", "clause": clause})]
                if malformed_first:
                    turns.append(self.fixture.tool("verify_travel_notice", {"subject": "机场大巴"}))
                    turns.append(model_stop(text))
                turns.append(model_stop({"kind": "partial", "text": text, "uncertainties": [gap], "evidence_ids": []}))
                self.model.side_effect = turns

                packet = self.ask(text=question)
                self.assertEqual(self.model.await_count, len(turns))
                self.assertEqual((packet["state"], packet["assistant_text"]), ("partial", text))
                self.assertIn(gap, packet["uncertainties"])
                if malformed_first:
                    notice = next(row for row in packet["trace"]["tools"] if row.get("name") == "verify_travel_notice")
                    self.assertEqual(notice.get("error"), "ambiguous_or_unverified_subject")
                    self.assertIn(notice["id"], packet["trace"]["model"][-1]["readback_ids"])
                result = packet["result"]
                card = result if result["kind"] == "task_suggestion" else result["task_suggestion"]
                self.assertEqual((card["task_type"], card["availability"]), ("flight_search", "ready"))
                self.assertIn("depart_date", card["missing_inputs"])
                self.assertIn("event: run.partial", self.client.get(f"/api/v2/runs/{packet['run_id']}/events").text)
                self.assertEqual(packet["trace"]["provider_attempts"], [])
                self.call.assert_not_awaited()

    def test_repeated_form_offers_keep_one_card_and_the_agents_final(self):
        question = "给我上海到贵阳的航班表单，日期我稍后补。另外帮我核实机场大巴末班时间。"
        text = "航班表单已准备好，请补日期并确认后提交。机场大巴末班时间尚未核实。"
        offers = []
        for call_id in ("first-offer", "repeat-offer"):
            tool = self.fixture.tool("offer_travel_form", {"task_type": "flight_search", "clause": question})
            tool[1]["choices"][0]["message"]["tool_calls"][0]["id"] = call_id
            offers.append(tool)
        self.model.side_effect = [*offers, model_stop({"kind": "partial", "text": text,
                                                      "uncertainties": ["末班时间待核实"], "evidence_ids": []})]
        packet = self.ask(text=question)
        self.assertEqual(self.model.await_count, 3)
        self.assertEqual(packet["trace"]["model"][-1]["readback_ids"], ["first-offer", "repeat-offer"])
        self.assertEqual((packet["state"], packet["result"]["availability"], packet["assistant_text"]),
                         ("partial", "ready", text))
        state = self.client.get(f"/api/v2/conversations/{self.cid}/state").json()
        self.assertEqual(state["suggestion_states"], {packet["result"]["suggestion_id"]: "ready"})
        self.call.assert_not_awaited()

    def test_mixed_read_and_form_keep_both_deliverables(self):
        clause = "顺便查一下上海到贵阳的航班"
        question = "查一下明天贵阳市区的天气，" + clause + "。"
        narration = "我核对了贵阳市区明天的预报。航班表单已准备好，请确认条件后提交。"
        answer = narration

        async def turn(messages, **options):
            readback = [row for row in messages if row["role"] == "tool"]
            if not readback:
                return self.fixture.tool("weather_forecast", {"place": "贵阳", "date": "2026-12-03"})
            if len(readback) == 1:
                return self.fixture.tool("offer_travel_form", {"task_type": "flight_search", "clause": clause})
            self.assertEqual([row["tool_call_id"] for row in readback],
                             ["ui-fixture-weather_forecast", "ui-fixture-offer_travel_form"])
            return 200, {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
                {"kind": "answer", "text": answer, "evidence_ids": [json.loads(readback[0]["content"])["evidence_id"]],
                 "uncertainties": []}, ensure_ascii=False)}}]}

        self.model.side_effect = turn
        packet = self.ask(text=question)
        self.assertEqual((packet["state"], packet["result"]["kind"]), ("completed", "answer"))
        self.assertEqual(packet["assistant_text"], narration)
        self.assertEqual(packet["result"]["task_suggestion"]["task_type"], "flight_search")
        self.assertTrue(packet["evidence_ids"])
        self.assertEqual([call.args[0] for call in self.call.await_args_list], ["weather_forecast"])
        self.new_chat()
        answer = "贵阳明天气温 99℃。航班表单已准备好，请确认条件后提交。"
        packet = self.ask(text=question)
        card = packet["result"]["task_suggestion"]
        self.assertNotIn("99℃", packet["assistant_text"])
        self.assertIn(card["reason"], packet["assistant_text"])
        self.assertIn("Open-Meteo", packet["assistant_text"])
        self.assertTrue(packet["evidence_ids"])

    def test_unverified_booking_claim_cannot_contradict_confirmation(self):
        text = "帮我查上海到贵阳的航班。"
        claim = "已查到航班，至少还有 10 张余票。"

        async def turn(messages, **options):
            if offer and not any(row["role"] == "tool" for row in messages):
                return self.fixture.tool("offer_travel_form", {"task_type": "flight_search", "clause": text})
            return 200, {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
                {"kind": "answer", "text": claim, "evidence_ids": [], "uncertainties": []},
                ensure_ascii=False)}}]}

        for offer in (False, True):
            with self.subTest(offer=offer):
                self.new_chat()
                self.model.side_effect = turn
                packet = self.ask(text=text)
                self.assertNotIn(claim, packet["assistant_text"])
                if offer:
                    self.assertEqual(packet["result"]["kind"], "task_suggestion")
                    self.assertIn(packet["result"]["reason"], packet["assistant_text"])
                else:
                    self.assertEqual(packet["state"], "partial")
                self.call.assert_not_awaited()

    def test_negated_candidate_reference_does_not_block_new_read(self):
        question = "这班先不用查了，改查贵阳市区明天的天气。"

        async def turn(messages, **options):
            self.assertIn("candidate_selection_hint", messages[0]["content"])
            tool = next((row for row in messages if row["role"] == "tool"), None)
            if tool is None:
                return self.fixture.tool("weather_forecast", {"place": "贵阳", "date": "2026-12-03"})
            return 200, {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
                {"kind": "answer", "text": "这是贵阳市区明天的预报。", "uncertainties": [],
                 "evidence_ids": [json.loads(tool["content"])["evidence_id"]]}, ensure_ascii=False)}}]}

        self.model.side_effect = turn
        packet = self.ask(text=question)
        self.assertEqual(packet["state"], "completed")
        self.assertEqual(packet["trace"]["routing"]["route_type"], "agent")
        self.assertEqual([call.args[0] for call in self.call.await_args_list], ["weather_forecast"])
        self.assertNotIn("没有可用的对应候选", packet["assistant_text"])

    def test_form_is_still_confirmable_when_final_model_reply_fails(self):
        text = "帮我查上海到贵阳的航班。"

        async def turn(messages, **options):
            if not any(row["role"] == "tool" for row in messages):
                return self.fixture.tool("offer_travel_form", {"task_type": "flight_search", "clause": text})
            return 200, {"choices": [{"finish_reason": "stop", "message": {"content": "invalid"}}]}

        self.model.side_effect = turn
        packet = self.ask(text=text)
        card = packet["result"]
        self.assertEqual((packet["state"], card["kind"]), ("partial", "task_suggestion"))
        self.assertIn(card["reason"], packet["assistant_text"])
        self.assertEqual(card["availability"], "ready")
        self.assertNotIn("未查到航班", packet["assistant_text"])
        self.call.assert_not_awaited()
        from backend import agent_storage
        chat = self.client.app.state.chat
        with chat.repo.connection() as db:
            _, state = agent_storage._read_state(db, self.cid)
        self.assertEqual(state["form_suggestions"]["items"][card["suggestion_id"]]["status"], "ready")

    def test_tentative_conditions_are_left_for_form_confirmation(self):
        result = self.ask(text="帮我查上海到贵阳的航班，日期可能是后天，还没定。")["result"]
        self.assertEqual(result["prefill"], {"origin": "上海", "destination": "贵阳"})
        self.assertIn("depart_date", result["missing_inputs"])
        self.new_chat()
        result = self.ask(text="帮我查酒店，可能住甲秀楼附近两晚，人数暂定两个成人。")["result"]
        self.assertTrue({"place_id", "nights", "adults"}.isdisjoint(result["prefill"]), result)
        following = self.ask(text="再帮我查一下上海到贵阳的航班。")["result"]
        self.assertNotIn("adults", following["prefill"])
        self.call.assert_not_awaited()

    def test_discussion_and_model_proposed_booking_tools_never_dispatch(self):
        blocked = {"searchHotels","getHotelDetail","hotel_search","search_flights","searchTrainTickets",
                   "get-tickets","get-station-code-by-names","resolve_airports"}
        for text, forced in [("住贵阳还是安顺更好？", "hotel_search"),
                             ("荔波值得去吗？", "search_flights"),
                             ("我们不想早起。", "get-tickets")]:
            with self.subTest(text=text):
                self.new_chat()
                offered = []
                async def propose(messages, **options):
                    offered.extend(t["function"]["name"] for t in options.get("tools") or [])
                    if self.model.await_count == 1:
                        return self.fixture.tool(forced, {})
                    return await self.fixture.turn(messages, **options)
                self.model.side_effect = propose
                result = self.ask(text=text)
                self.assertNotEqual(result["result"]["kind"], "task_suggestion")
                self.assertTrue(blocked.isdisjoint(offered), offered)
                self.assertTrue(blocked.isdisjoint(c.args[0] for c in self.call.await_args_list))
                self.assertTrue({"rollinggo","flights","12306"}.isdisjoint(c.args[0] for c in self.discover.await_args_list))
                self.assertNotIn(forced, result["assistant_text"])

    def test_unoffered_hotel_call_during_a_weather_lookup_cannot_reach_supplier(self):
        offered = []
        async def propose(messages, **options):
            offered.append([spec["function"]["name"] for spec in options.get("tools") or []])
            if len(offered) == 1:
                return self.fixture.tool("hotel_search", {
                    "place_id": "guiyang", "check_in": "2026-12-03", "nights": 1, "adults": 2, "rooms": 1})
            return await self.fixture.turn(messages, **options)

        self.model.side_effect = propose
        packet = self.ask(text="明天贵阳天气怎么样？")
        self.assertIn("weather_forecast", offered[0])
        self.assertNotIn("hotel_search", offered[0])
        self.assertNotIn("rollinggo", [c.args[0] for c in self.discover.await_args_list])
        self.assertTrue(all(c.args[0] == "weather_forecast" for c in self.call.await_args_list))
        self.assertNotIn("hotel_search", packet["assistant_text"])
        self.assertTrue(any(row.get("error") == "invalid_call_alias" for row in packet["trace"]["tools"]))

    def test_partial_knowledge_reply_delivers_the_attributed_excerpt(self):
        from backend.agent.runtime import partial_from_observations
        hit = {"title": "青岩游记", "excerpt": "当次从北门进古镇。", "source_url": "https://example.org/qingyan"}
        read = {"name": "search_guizhou_knowledge", "status": "PASS", "observed": {
            "hits": [hit], "freshness_notice": "旧游记只供参考。"}}
        text = partial_from_observations([read, read])
        self.assertEqual(text.count(hit["excerpt"]), 1)
        self.assertIn(hit["source_url"], text)
        self.assertIn(read["observed"]["freshness_notice"], text)

    def test_supported_weather_uses_only_weather_and_returns_evidence(self):
        packet = self.ask(text="明天贵阳天气怎么样？")
        self.assertEqual(packet["state"], "completed", packet["assistant_text"])
        self.assertTrue(packet["evidence_ids"])
        self.assertEqual([c.args[0] for c in self.call.await_args_list], ["weather_forecast"])
        self.assertIn("open-meteo", [c.args[0] for c in self.discover.await_args_list])

    def test_validated_form_reuses_only_unexpired_same_parameters(self):
        form = {"task_type": "map_route", "parameters": {
            "origin": "guiyang-north", "destination": "jiaxiu-entry", "mode": "car"}}
        original = self.ask(task_request=form)
        self.assertEqual(original["result"]["kind"], "structured_task")
        card = original["result"]["cards"][0]
        cached = self.ask(task_request=form)
        self.assertEqual(cached["result"]["query_id"], original["result"]["query_id"])
        self.assertEqual(cached["result"]["cards"][0]["candidate_id"], card["candidate_id"])
        self.assertEqual(self.call.await_count, 1)
        refreshed = self.ask(text="重新查询", result_action={"action":"requery",
            "query_id": original["result"]["query_id"], "candidate_id": card["candidate_id"]})
        self.assertNotEqual(refreshed["result"]["query_id"], original["result"]["query_id"])
        self.assertEqual(self.call.await_count, 2)
        form["parameters"]["mode"] = "walk"
        changed = self.ask(task_request=form)
        self.assertEqual(self.call.await_count, 3)
        self.now += timedelta(minutes=11)
        newer = self.ask(task_request=form)
        self.assertNotEqual(newer["result"]["query_id"], changed["result"]["query_id"])
        self.assertEqual([c.args[0] for c in self.call.await_args_list], ["route"] * 4)
        self.model.assert_not_awaited()

    def test_switch_task_replaces_the_previous_suggestion(self):
        hotel = self.ask(text="帮我查贵阳甲秀楼附近的酒店。")
        flight = self.ask(text="先不查酒店，改查上海到贵阳的航班。")
        self.assertEqual(hotel["result"]["task_type"], "hotel_search")
        self.assertEqual(flight["result"]["task_type"], "flight_search")
        self.assertNotIn("place_id", flight["result"]["prefill"])
        self.call.assert_not_awaited()
        self.assertTrue({"rollinggo", "flights", "12306"}.isdisjoint(c.args[0] for c in self.discover.await_args_list))

    def test_separate_booking_requests_keep_their_own_parameters_and_order(self):
        packet = self.ask(text="先查明天上海到贵阳的航班，2位成人，再查后天贵阳甲秀楼附近的酒店。")
        flight = packet["result"]
        hotel, = flight["task_suggestions"]
        self.assertEqual((flight["task_type"], hotel["task_type"]), ("flight_search", "hotel_search"))
        self.assertEqual(flight["prefill"], {"origin": "上海", "destination": "贵阳",
                                           "depart_date": "2026-12-03", "adults": 2})
        self.assertEqual(hotel["prefill"], {"place_id": "jiaxiulou", "check_in": "2026-12-04"})
        self.model.assert_awaited()
        self.assertTrue({"rollinggo", "flights", "12306"}.isdisjoint(c.args[0] for c in self.discover.await_args_list))
        self.call.assert_not_awaited()
        self.new_chat()
        result = self.ask(text="帮我查明天上海到贵阳的航班，同时查甲秀楼附近的酒店。")["result"]
        self.assertIn("check_in", result["task_suggestions"][0]["missing_inputs"])

    def test_weather_survives_negation_or_a_second_sentence_after_a_train_query(self):
        for phrase, task in [("帮我查明天贵阳天气，别查酒店。", None),
                             ("不要再查酒店，我想查明天贵阳天气。", None),
                             ("明天上海到贵阳有哪些车？我想查贵阳的天气。", "rail_search")]:
            with self.subTest(phrase=phrase):
                self.new_chat()
                result = self.ask(text=phrase)
                self.assertEqual(result["trace"]["routing"]["route_type"], "agent")
                self.assertEqual([c.args[0] for c in self.call.await_args_list], ["weather_forecast"])
                self.assertTrue(result["evidence_ids"])
                self.assertEqual(result["result"].get("task_suggestion", {}).get("task_type"), task)

    def test_map_alternatives_require_selection_and_retain_only_the_unambiguous_side(self):
        queries = [("从贵阳北站到甲秀楼或者青岩古镇怎么走？", {"origin": "guiyang-north"}, "destination"),
                   ("从贵阳北站或贵阳东站到甲秀楼怎么走？", {"destination": "jiaxiu-entry"}, "origin")]
        for question, confirmed, missing in queries:
            with self.subTest(question=question):
                self.new_chat()
                suggestion = self.ask(text=question)["result"]
                self.assertEqual(suggestion["task_type"], "map_route")
                self.assertEqual(suggestion["prefill"], confirmed)
                self.assertIn(missing, suggestion["missing_inputs"])
                self.model.assert_awaited()
                self.assertTrue({"rollinggo", "flights", "12306"}.isdisjoint(c.args[0] for c in self.discover.await_args_list))
                self.call.assert_not_awaited()
