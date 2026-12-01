"""R05 skill contracts and native tool readback through authenticated chat."""
import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.skills.registry import PROJECT_ROOT, SKILL_IDS, load_registry
from test_r04_conditions import DAY, fixture


class SkillContracts(unittest.TestCase):
    def test_t05_01(self):
        from backend.skills.runtime import skill_index
        registry = load_registry()
        rows = skill_index(registry, {"weather.forecast"})
        self.assertEqual([r["id"] for r in rows], list(SKILL_IDS))
        for row in rows:
            entry = registry[row["id"]]
            self.assertEqual((row["name"], row["content_hash"]), (entry["name"], entry["content_hash"]))
            self.assertEqual(row["tasks"], entry["trigger"])
            self.assertEqual(row["description"], entry["description"])
            self.assertTrue(row["readable"])
            self.assertEqual(row["binding_status"], entry["binding_status"])
            self.assertNotIn(entry["document"], json.dumps(row, ensure_ascii=False))
        weather = next(r for r in rows if r["id"] == "S5")
        self.assertIn("weather.forecast", weather["required_capabilities"])
        self.assertNotIn("weather.forecast", weather["missing_capabilities"])
        self.assertIn("trip.patch_preview", weather["missing_capabilities"])

    def test_t05_02(self):
        from backend.skills.runtime import read_skill
        with patch.object(Path, "read_text", side_effect=AssertionError("unexpected read")):
            for bad in ("XX", "../.env", "backend.agent.runtime", "os:system"):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    read_skill(bad)

    def test_t05_03(self):
        from backend.skills.runtime import MAX_BODY_BYTES, read_skill
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "skills"
            shutil.copytree(PROJECT_ROOT / "skills", root)
            path = root / "S5" / "SKILL.md"
            registry = load_registry(root, include_documents=False)
            first = read_skill("S5", root=root, registry=registry)
            body = "天气" * MAX_BODY_BYTES
            path.write_text(body, encoding="utf-8")
            second = read_skill("S5", root=root, registry=registry)
            self.assertNotEqual(first["content_hash"], second["content_hash"])
            self.assertEqual(second["content_hash"], hashlib.sha256(body.encode()).hexdigest())
            self.assertTrue(second["truncated"])
            self.assertLessEqual(len(second["body"].encode()), MAX_BODY_BYTES)


class SkillChat(unittest.TestCase):
    setUp = fixture.setUp
    discover = fixture.discover
    provider = fixture.provider
    ask = fixture.ask
    session_state = fixture.session_state
    model_packet = staticmethod(fixture.model_packet)

    def answer(self, messages, **kwargs):
        self.prompt = messages[0]["content"]
        self.offered = {spec["function"]["name"] for spec in kwargs.get("tools") or ()}
        self.readbacks = {m["tool_call_id"]: json.loads(m["content"]) for m in messages if m["role"] == "tool"}
        for i, (name, args) in enumerate(self.sequence):
            ident = f"step-{i}"
            choice = kwargs.get("tool_choice")
            if isinstance(choice, dict) and choice["function"]["name"] != name:
                continue
            if ident not in self.readbacks and name in self.offered and choice != "none":
                return self.model_packet(tool_calls=[{"id": ident, "type": "function", "function": {
                    "name": name, "arguments": json.dumps(args)}}])
        ids = [r["evidence_id"] for r in self.readbacks.values() if "evidence_id" in r]
        text = "已查看。"
        for obj in self.readbacks.values():
            data = obj.get("data", {})
            data = data.get("result", data)
            if data.get("flights") and data["flights"][0].get("flight_numbers"):
                text = f"查到航班 {data['flights'][0]['flight_numbers'][0]}。"
            if data.get("temperature_c"):
                text = f"最低气温 {data['temperature_c'][0]} ℃。"
            if data.get("options") and data["options"][0].get("number"):
                text = f"查到航班 {data['options'][0]['number']}。"
        return self.model_packet(content=json.dumps({"kind": "answer", "text": text, "uncertainties": [],
                                                    "evidence_ids": ids}))

    def test_t05_04(self):
        self.sequence = [("read_skill", {"skill_id": "S5"})]
        from backend.skills.registry import _read_document
        with patch("backend.skills.runtime._read_document", wraps=_read_document) as reader, \
                patch("backend.skills.registry._read_document", side_effect=AssertionError("unrequested body read")):
            result = self.ask("明天贵阳的天气适合户外活动吗？")["result"]
        self.assertEqual([call.args[1] for call in reader.call_args_list], ["S5"])
        self.assertIn("read_skill", self.offered)
        self.assertIn("贵州路线规划", self.prompt)
        actual = self.readbacks["step-0"]["data"]
        entry = load_registry()["S5"]
        self.assertEqual((actual["body"], actual["content_hash"], actual["version"]),
                         (entry["document"], entry["content_hash"], entry["version"]))
        self.assertNotIn(entry["document"], self.prompt)
        self.assertNotIn("evidence_id", self.readbacks["step-0"])
        trace = result["trace"]
        self.assertEqual(trace["skill_ids"], ["S5"])
        self.assertEqual(trace["skill_reads"], [{"skill_id": "S5", "origin": "model_requested",
                         "tool_call_id": "step-0", "content_hash": entry["content_hash"]}])

    def test_t05_05(self):
        self.chat.limits.pop("open-meteo", None)
        self.sequence = [("read_skill", {"skill_id": "S5"})]
        result = self.ask("明天贵阳会下雨吗？")["result"]
        data = self.readbacks["step-0"]["data"]
        self.assertIn("weather.forecast", data["missing_capabilities"])
        self.assertFalse(data["executable"])
        self.assertEqual(result["evidence_ids"], [])
        self.assertFalse(any("provider" in row for row in self.turn_calls))

    def test_t05_06(self):
        rows = self.client.get("/api/v2/chat/capabilities").json()["skills"]
        self.assertEqual([row["id"] for row in rows], list(SKILL_IDS))
        self.assertTrue(all(row["readable"] and not row["executable"] for row in rows))
        self.assertTrue(all(row["binding_status"] == "unbound" for row in rows))
        from backend.skills.registry import RegistryError
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "skills"
            shutil.copytree(PROJECT_ROOT / "skills", root)
            path = root / "manifest.json"
            manifest = json.loads(path.read_bytes())
            item = manifest["skills"][0]
            item.update(status="bound", binding_status="bound", handler="backend.skills.registry:absent",
                        entrypoint="backend.skills.registry:absent")
            path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaises(RegistryError) as err:
                load_registry(root)
            self.assertEqual(err.exception.code, "skills.handler_function_missing")
            item["handler"] = item["entrypoint"] = "backend.skills.registry:load_registry"
            path.write_text(json.dumps(manifest), encoding="utf-8")
            for field in ("input_schema", "output_schema"):
                schema = root / item[field]
                saved = schema.read_bytes()
                schema.write_text("{}", encoding="utf-8")
                with self.assertRaises(RegistryError) as err:
                    load_registry(root)
                self.assertEqual(err.exception.code, "skills.schema_root_not_object")
                schema.write_bytes(saved)

    def test_t05_07(self):
        def no_detail(name, args):
            if name == "getHotelDetail":
                self.observed.append({"provider": name, "parameters": args})
                return {"success": True, "hotelId": 12, "roomRatePlans": []}
            return self.provider(name, args)
        self.chat.registry.call.side_effect = no_detail
        self.sequence = [("read_skill", {"skill_id": "E3"}), ("hotel_search", {
            "place_id": "guiyang", "check_in": DAY, "nights": 1, "adults": 2, "rooms": 1})]
        result = self.ask("明天两位成人在贵阳市区住一晚，一间房，查酒店的总价和退订条件。")["result"]
        self.assertEqual(result["state"], "partial")
        data = result["result"]
        self.assertEqual(data["detail_status"], "missing")
        self.assertEqual(self.readbacks["step-0"]["data"]["skill_id"], "E3")
        with self.chat.repo.connection() as db:
            state = json.loads(db.execute("SELECT state_json FROM conversation_state WHERE conversation_id=?",
                                          (self.cid,)).fetchone()["state_json"])
        goal = next(g for g in state["task_state"]["goals"] if "hotel.search" in g["capability_ids"])
        self.assertEqual((goal["status"], goal["blocked_reason"]), ("partial", "hotel_detail_missing"))
        self.assertTrue(data["candidates"])
        self.assertTrue(all(c["stay_total_fen"] is None and not c["cancellation"].get("terms")
                            for c in data["candidates"]))
        self.assertNotIn("免费取消", result["assistant_text"])

    def check_chain(self, skill, name, capability, question, args):
        self.sequence = [("read_skill", {"skill_id": skill}), (name, args)]
        result = self.ask(question)["result"]
        trace = result["trace"]
        self.assertEqual(trace["selected_skill_ids"], [skill])
        self.assertEqual(trace["loaded_skill_ids"], [skill])
        read = self.readbacks["step-0"]["data"]
        self.assertEqual(read["body"], load_registry()[skill]["document"])
        business = self.readbacks["step-1"]
        evidence = business["evidence_id"]
        self.assertIn(evidence, result["evidence_ids"])
        self.assertIn({"S5": "℃", "E3": "喷水池酒店", "S3": "CA1234"}[skill], result["assistant_text"])
        chain, = trace["skill_activity"]
        self.assertEqual(chain["skill_id"], skill)
        self.assertEqual(chain["executed_capabilities"], [capability])
        self.assertEqual(chain["consumed_evidence_ids"], [evidence])
        self.assertEqual(chain["observation_call_ids"], ["step-1"])
        self.assertTrue(chain["related_goal_ids"])
        self.assertIn("step-0", trace["model"][1]["readback_ids"])
        self.assertTrue(any(row.get("provider") for row in self.turn_calls))
        print(json.dumps({"skill": skill, "activity": chain, "calls": self.turn_calls,
                          "model_turns": len(trace["model"]), "reply": result["assistant_text"]},
                         ensure_ascii=False))

    def test_t05_08(self):
        self.check_chain("S5", "weather_forecast", "weather.forecast", "查明天贵阳天气，户外活动带伞吗？",
                         {"place": "贵阳", "date": DAY})

    def test_t05_09(self):
        self.check_chain("E3", "hotel_search", "hotel.search", "明天两位成人在贵阳市区住一晚，一间房，查酒店。",
                         {"place_id": "guiyang", "check_in": DAY, "nights": 1, "adults": 2, "rooms": 1})
        self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]
        self.check_chain("S3", "search_flights", "flight.search", "明天上海浦东飞贵阳，两位成人，直飞多少钱？",
                         {"origin": "PVG", "destination": "KWE", "depart_date": DAY, "adults": 2})

    def test_t05_10(self):
        self.sequence = []
        result = self.ask("什么是酒店的不可退房价？")["result"]
        self.assertEqual(result["trace"]["skill_reads"], [])
        self.assertFalse(any("provider" in row for row in self.turn_calls))
        self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]
        self.sequence = [("read_skill", {"skill_id": "E3"}), ("read_skill", {"skill_id": "S5"})]
        result = self.ask("明天两位成人在贵阳市区住一晚，一间房，请查酒店和贵阳天气。")["result"]
        self.assertEqual(result["trace"]["loaded_skill_ids"], ["E3", "S5"])
        self.assertEqual(set(self.readbacks), {"step-0", "step-1"})
        self.assertFalse(result["evidence_ids"])
        self.assertEqual(result["trace"]["skill_load_counts"], {"model_requested": 2, "server_preload": 0})
