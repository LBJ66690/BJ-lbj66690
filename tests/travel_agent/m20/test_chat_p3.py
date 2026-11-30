"""Third-batch fault injection through the authenticated messages endpoint."""
import asyncio
import threading
import json
import unittest
from uuid import uuid4
import test_chat_p1
import test_chat_p2
from backend.tools.registry import MCPRegistryError

Q = "查明天从上海虹桥站到贵阳北站的高铁，2位成人，二等座多少钱？"


class Recovery(unittest.TestCase):
    setUp = test_chat_p1.TouristChat.setUp
    ask = test_chat_p1.TouristChat.ask
    discover = test_chat_p1.TouristChat.discover

    def answer(self, messages, **kwargs):
        reads = [json.loads(m["content"]) for m in messages if m["role"] == "tool"]
        if not reads or reads[-1].get("status") == "error" and kwargs["tool_choice"] != "none":
            date = "明天" if self._testMethodName == "test_correct_date" and not reads else test_chat_p2.DAY
            args = {"origin":"上海虹桥站","destination":"贵阳北站","date":date}
            call = {"id":uuid4().hex,"type":"function","function":{"name":"get-tickets","arguments":json.dumps(args)}}
            return test_chat_p2.SecondBatch.model_packet(tool_calls=[call])
        return test_chat_p2.SecondBatch.model_packet(content=json.dumps(dict(kind="answer",text="查询结束。",uncertainties=[],evidence_ids=[])))

    def provider(self, name, args):
        if name == "get-tickets" and self._testMethodName == "test_timeout" and not self.timed_out:
            self.timed_out = True
            raise MCPRegistryError("timeout")
        return test_chat_p2.SecondBatch.provider(self,name,args)

    def trip(self):
        self.observed = []
        self.timed_out = False
        self.chat.registry.call.side_effect = self.provider
        run = self.ask(Q)
        self.assertEqual(run["state"],"completed",run["result"]["trace"])
        self.assertIn("G1321",run["result"]["assistant_text"])
        return run["result"]["trace"]

    def test_correct_date(self):
        trace = self.trip()
        self.assertEqual(trace["tools"][0]["feedback"]["field"],"date")
        self.assertEqual(self.chat.registry.call.await_count,2)

    def test_timeout(self):
        self.trip()
        self.assertEqual(self.chat.registry.call.await_count,3)

    def test_cache(self):
        self.trip()
        initial = self.chat.registry.discover.await_count
        self.trip()
        self.assertEqual(self.chat.registry.discover.await_count,initial)

    def test_weather_while_hotel_discovery_waits(self):
        blocked, release = threading.Event(), threading.Event()
        self.chat.limits["open-meteo"] = asyncio.Semaphore(1)
        async def discover(service):
            if service == "rollinggo":
                blocked.set()
                await asyncio.to_thread(release.wait, 6)
            if service == "open-meteo":
                return [dict(alias="weather", original_name="weather_forecast", service_id=service,
                             input_schema={"type":"object"}, description="weather")]
            return self.discover(service)
        def model(messages, **kwargs):
            if any(t["function"]["name"] == "weather" for t in kwargs.get("tools") or []) and not any(m["role"]=="tool" for m in messages):
                args = {"place":"贵阳","date":test_chat_p2.DAY}
                return test_chat_p2.SecondBatch.model_packet(tool_calls=[{"id":"wx","type":"function",
                    "function":{"name":"weather","arguments":json.dumps(args)}}])
            return test_chat_p2.SecondBatch.model_packet(content=json.dumps(dict(kind="answer",text="预报气温10到20度。",uncertainties=[],evidence_ids=[])))
        self.chat.model.turn.side_effect = model
        self.chat.registry.discover.side_effect = discover
        self.chat.registry.call.return_value = {"timezone":"Asia/Shanghai","daily":{"time":[test_chat_p2.DAY],
            "temperature_2m_min":[10],"temperature_2m_max":[20],"precipitation_probability_max":[15]},
            "daily_units":{"temperature_2m_min":"°C","temperature_2m_max":"°C","precipitation_probability_max":"%"}}
        try:
            hotel = self.client.post(f"/api/v2/conversations/{self.cid}/messages",json={
                "text":"明天2位成人贵阳酒店住1晚1间房，查房价。","client_request_id":uuid4().hex}).json()["run_id"]
            self.assertTrue(blocked.wait(3))
            self.cid = self.client.post("/api/v2/conversations",json={}).json()["id"]
            run = self.ask("贵阳明天气温多少，会下雨吗？")
            self.assertEqual(run["state"], "completed", run)
            self.assertTrue(any(t.get("name")=="weather_forecast" and t["status"]=="PASS" for t in run["result"]["trace"]["tools"]))
            self.assertEqual(self.client.get("/api/v2/runs/"+hotel).json()["state"],"running")
        finally:
            release.set()

    def test_bundle_hotel_timeout_preserves_flight(self):
        self.observed = []
        def provider(name, args):
            if name == "searchHotels":
                raise MCPRegistryError("timeout")
            return test_chat_p2.SecondBatch.provider(self, name, args)
        def model(messages, **kwargs):
            reads = [m for m in messages if m["role"] == "tool"]
            if len(reads) < 2:
                name, args = [("search_flights", {"origin":"SHA","destination":"KWE","depart_date":test_chat_p2.DAY,"adults":2}),
                              ("hotel_search", {"place_id":"guiyang","check_in":test_chat_p2.DAY,"adults":2,"rooms":1,"nights":1})][len(reads)]
                return test_chat_p2.SecondBatch.model_packet(tool_calls=[{"id":uuid4().hex, "type":"function",
                    "function":{"name":name,"arguments":json.dumps(args)}}])
            return test_chat_p2.SecondBatch.model_packet(content=json.dumps(dict(kind="answer",text="已查完。",uncertainties=[],evidence_ids=[])))
        self.chat.registry.call.side_effect = provider
        self.chat.model.turn.side_effect = model
        run = self.ask("查明天上海到贵阳的机票和酒店，2位成人，住1晚1间房。")
        self.assertEqual(run["state"],"partial")
        for expected in ("CA1234","420","酒店服务超时"):
            self.assertIn(expected,run["result"]["assistant_text"])

    def test_failed_discovery_recovers(self):
        async def discover(service):
            if not self.failed:
                self.failed = True
                raise MCPRegistryError("timeout")
            return self.discover(service)
        self.failed = False
        self.chat.registry.discover.side_effect = discover
        first = self.ask(Q)
        self.assertNotEqual(first["state"], "completed")
        self.assertTrue(any(d.get("error") == "timeout" for d in first["result"]["trace"]["discovery"]))
        self.trip()

    def test_empty_result_is_not_retried(self):
        self.observed = []
        def empty(name, args):
            return {"result": []} if name == "get-tickets" else test_chat_p2.SecondBatch.provider(self, name, args)
        self.chat.registry.call.side_effect = empty
        result = self.ask(Q)
        self.assertEqual(result["state"], "partial")
        self.assertEqual(self.chat.registry.call.await_count, 2)
        self.assertIn(test_chat_p2.DAY, result["result"]["assistant_text"])
        self.assertNotIn("G1321", result["result"]["assistant_text"])

    def test_repeated_flight_read_reuses_result(self):
        self.observed = []
        self.chat.registry.call.side_effect = lambda name,args: test_chat_p2.SecondBatch.provider(self,name,args)
        def model(messages, **kwargs):
            reads = [m for m in messages if m["role"]=="tool"]
            if len(reads) < 2:
                args = {"origin":"SHA","destination":"KWE","depart_date":test_chat_p2.DAY,"adults":2}
                return test_chat_p2.SecondBatch.model_packet(tool_calls=[{"id":uuid4().hex,"type":"function",
                    "function":{"name":"search_flights","arguments":json.dumps(args)}}])
            self.assertEqual(reads[0]["content"], reads[1]["content"])
            return test_chat_p2.SecondBatch.model_packet(content=json.dumps(dict(kind="partial",text="酒店待查。",uncertainties=[],evidence_ids=[])))
        self.chat.model.turn.side_effect = model
        run = self.ask("查明天上海到贵阳的机票和酒店，2位成人，住1晚1间房。")
        self.assertEqual(self.chat.registry.call.await_count,1)
        self.assertEqual([t["status"] for t in run["result"]["trace"]["tools"]], ["PASS","reused"])

    def test_overlapping_failed_discoveries_share_one_attempt(self):
        async def slow(service):
            await asyncio.sleep(.03)
            raise MCPRegistryError("timeout")
        self.chat.registry.discover.side_effect = slow
        async def exercise():
            await asyncio.gather(self.chat.catalog({"12306"}), self.chat.catalog({"12306"}))
        asyncio.run(exercise())
        self.assertEqual(self.chat.registry.discover.await_count, 1)
        asyncio.run(self.chat.catalog({"12306"}))
        self.assertEqual(self.chat.registry.discover.await_count, 2)

    def test_permission_change_invalidates_discovery(self):
        registry = self.chat.registry
        registry.allowed = {"12306": {"get-tickets"}}
        def permitted(service):
            return [entry for entry in self.discover(service) if entry["original_name"] in registry.allowed[service]]
        registry.discover.side_effect = permitted
        asyncio.run(self.chat.catalog({"12306"}))
        registry.allowed["12306"].clear()
        self.assertEqual(asyncio.run(self.chat.catalog({"12306"})), [])
        self.assertEqual(registry.discover.await_count, 2)

    def test_repeated_timeout_stops(self):
        self.observed = []
        def unavailable(name, args):
            if name == "get-tickets":
                raise MCPRegistryError("timeout")
            return test_chat_p2.SecondBatch.provider(self, name, args)
        self.chat.registry.call.side_effect = unavailable
        run = self.ask(Q)
        self.assertEqual(run["state"], "partial")
        self.assertIn("超时", run["result"]["assistant_text"])
        self.assertEqual(self.chat.registry.call.await_count, 3)
