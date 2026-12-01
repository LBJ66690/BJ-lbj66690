"""R10.3 accepted observations, pagination and historical evidence via chat."""
import json
import unittest

from backend import agent_storage
from backend.config import RuntimeSettings
import test_r04_conditions as fixtures
from test_r06_policy import corpus, original


DAY = fixtures.DAY
FLIGHT = "search_flights"
PAGE = "read_observation"
NOTICE = "verify_travel_notice"
URL = "https://www.guiyang.gov.cn/r10-old-notice"
QUESTION = "两位成人查明天上海浦东机场到贵阳龙洞堡机场的机票，只要单人裸票不超过300元的候选。"
SECRET = "fixture-sensitive-token-r10"


class Evidence(unittest.TestCase):
    setUp = fixtures.fixture.setUp
    discover = fixtures.fixture.discover
    ask = fixtures.fixture.ask
    session_state = fixtures.fixture.session_state
    model_packet = staticmethod(fixtures.fixture.model_packet)
    default_provider = fixtures.fixture.provider

    def provider(self, name, params):
        if name != FLIGHT:
            return self.default_provider(name, params)
        self.sends += 1
        flights = []
        for i in range(1, self.rows + 1):
            number = f"CA880{i}"
            price = 450 if i < self.rows else 290
            flights.append({"flight_numbers": [number], "price": price, "api_key": SECRET,
                            "legs": [{"flight_number": number, "origin": "PVG", "destination": "KWE",
                                      "depart_local": f"{DAY}T09:00", "arrive_local": f"{DAY}T12:00"}]})
        return {"source": "variflight", "depart_date": DAY, "price_scope": "per_traveler_base_fare",
                "source_url": "https://www.variflight.com/", "data_mode": "fixture",
                "origin": "PVG", "destination": "KWE", "currency": "CNY", "flights": flights}

    def call(self, name, parameters, identifier):
        return self.model_packet(tool_calls=[{"id": identifier, "type": "function", "function": {
            "name": name, "arguments": json.dumps(parameters, ensure_ascii=False)}}])

    def final(self, text, ids=()):
        return self.model_packet(content=json.dumps({"kind": "answer", "text": text,
                                                     "uncertainties": [], "evidence_ids": list(ids)},
                                                    ensure_ascii=False))

    def answer(self, messages, **kwargs):
        reads = [json.loads(row["content"]) for row in messages if row["role"] == "tool"]
        self.reads = reads
        self.prompts = messages
        self.model_decisions += 1
        if not reads:
            if self.scenario == "historical":
                return self.call(NOTICE, {"subject": "甲秀楼", "claim_type": "opening",
                                          "target_date": DAY, "known_urls": [URL]}, "official")
            return self.call(FLIGHT, {"origin": "PVG", "destination": "KWE", "depart_date": DAY,
                                      "adults": 2}, "flights")
        first = reads[0]
        evidence_id = first.get("evidence_id")
        if self.scenario == "historical":
            return self.final("根据这份历史来源，目标日甲秀楼开放。", [evidence_id] if evidence_id else [])
        if self.scenario == "forged" and not any("转换为此 JSON" in str(row.get("content")) for row in messages):
            return self.final("裸票参考 290 元。", ["an-evidence-id-not-in-this-run"])
        offered = {row["function"]["name"] for row in kwargs.get("tools") or []}
        if self.scenario in {"page", "foreign"} and len(reads) == 1 and PAGE in offered:
            return self.call(PAGE, {"observation_id": self.foreign_id or first["observation_id"],
                                    "cursor": first["next_cursor"]}, "page")
        rows = (reads[-1].get("data") or {}).get("flights", [])
        matches = [row for row in rows if row["price"] <= 300]
        if self.scenario == "price_guard":
            return self.final("两位成人合计 290 元。", [evidence_id] if evidence_id else [])
        selected = f'{matches[0]["flight_numbers"][0]} 单人裸票 290 元，税费未知。' if matches else "暂未找到符合要求的候选。"
        return self.final(selected, [evidence_id] if evidence_id else [])

    def start(self, scenario, rows=6, question=QUESTION):
        self.rows, self.sends, self.model_decisions = rows, 0, 0
        self.foreign_id = getattr(self, "foreign_id", None)
        self.scenario = scenario
        return self.ask(question)["result"]

    def record(self, result, name=FLIGHT):
        return next(row for row in result["trace"]["observations"] if row["tool"] == name)

    def test_t10_10_sixth_flight_requires_local_page_not_a_new_query(self):
        result = self.start("page")
        initial, page = self.reads
        meta = self.record(result)
        self.assertEqual(len(initial["data"]["flights"]), 5)
        self.assertTrue(initial["truncated"])
        self.assertEqual(initial["observation_id"], meta["observation_id"])
        self.assertEqual(page["observation_id"], meta["observation_id"])
        self.assertEqual([item["flight_numbers"][0] for item in page["data"]["flights"]], ["CA8806"])
        self.assertFalse(page["truncated"])
        self.assertEqual(self.sends, 1)
        self.assertEqual(result["trace"]["dispatch_budget"]["local_actions"][PAGE], 1)
        self.assertIn("CA8806", result["assistant_text"])
        self.assertEqual(result["evidence_ids"], [meta["evidence_id"]])
        self.assertNotIn(SECRET, json.dumps(self.prompts, ensure_ascii=False))
        with self.chat.repo.connection() as db:
            encoded = db.execute("SELECT result_json FROM runs WHERE id=?", (result["run_id"],)).fetchone()[0]
        private = json.loads(encoded)["_observation_archive"]
        full, = private
        self.assertEqual(full["observation_id"], meta["observation_id"])
        self.assertEqual(len(full["data"]["flights"]), 6)
        self.assertNotIn(SECRET, encoded)
        self.assertNotIn("_observation_archive", result)
        history = self.client.get(f"/api/v2/conversations/{self.cid}/runs").json()
        self.assertNotIn("_observation_archive", history["items"][0]["result"])
        snapshot, events = agent_storage.run_snapshot(
            self.chat.repo, self._owner(result["run_id"]), result["run_id"])
        self.assertNotIn("_observation_archive", json.dumps([snapshot, events], ensure_ascii=False))

    def _owner(self, run_id):
        with self.chat.repo.connection() as db:
            return db.execute("SELECT owner_id FROM runs WHERE id=?", (run_id,)).fetchone()[0]

    def test_t10_11_current_conversation_only(self):
        first = self.start("page")
        self.foreign_id = self.record(first)["observation_id"]
        previous = self.cid
        self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]
        second = self.start("foreign")
        self.assertNotEqual(previous, self.cid)
        self.assertEqual(self.reads[-1]["code"], "unknown_observation")
        self.assertEqual(second["evidence_ids"], [self.record(second)["evidence_id"]])
        self.assertNotEqual(first["evidence_ids"], second["evidence_ids"])
        self.assertEqual(self.sends, 1)

    def test_t10_12_invented_evidence_is_rejected_once_then_repairs(self):
        result = self.start("forged", rows=1)
        self.assertEqual(self.model_decisions, 3)
        self.assertEqual(self.sends, 1)
        self.assertIn("unknown_evidence", [r.get("format_error") for r in result["trace"]["model"]])
        self.assertEqual(result["evidence_ids"], [self.record(result)["evidence_id"]])
        self.assertIn("CA8801", result["assistant_text"])

    def test_t10_13_flight_scope_and_unknown_tax_survive_summary(self):
        result = self.start("price_guard", rows=1)
        summary = self.reads[0]
        data = summary["data"]
        self.assertEqual(summary["data_mode"], "fixture")
        self.assertEqual((data["origin"], data["destination"], data["depart_date"]), ("PVG", "KWE", DAY))
        self.assertEqual((data["currency"], data["price_scope"], data["tax_status"]),
                         ("CNY", "per_traveler_base_fare", "unknown"))
        self.assertEqual(data["flights"][0]["price"], 290)
        self.assertEqual(summary["applicability"]["adults"], 2)
        self.assertTrue(summary["source_refs"])
        self.assertNotIn("两位成人合计 290 元", result["assistant_text"])
        self.assertIn("单人裸票 290 元", result["assistant_text"])

    def test_t10_14_expired_notice_evidence_is_history_only(self):
        captures = corpus(original("甲秀楼2025年12月1日至2025年12月31日正常开放。", URL,
                                    timestamp="2025-12-02T10:00:00+08:00"))
        self.chat.official_corpus = captures
        self.chat.corpus_status = "ready"
        self.chat.settings = RuntimeSettings({"TRAVEL_EVIDENCE_MODE": "offline"}, {})
        result = self.start("historical", question=f"核对{DAY}甲秀楼开放的官方公告 {URL}")
        metadata = self.record(result, NOTICE)
        self.assertEqual(metadata["citation_scope"], "historical")
        self.assertIsNone(metadata["evidence_id"])
        self.assertIsNone(self.reads[0].get("evidence_id"))
        self.assertEqual(self.reads[0]["source_refs"][0]["effective_to"], "2025-12-31")
        self.assertEqual(result["evidence_ids"], [])
        self.assertEqual(result["state"], "partial")
        self.assertIn(URL, result["assistant_text"])
        self.assertIn("待核实", result["assistant_text"])
        self.assertNotIn("目标日甲秀楼开放", result["assistant_text"])
