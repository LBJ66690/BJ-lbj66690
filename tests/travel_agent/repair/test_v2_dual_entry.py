"""Ensure manual records reach the ordinary chat model through the existing API."""
from datetime import timedelta
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from backend.agent.dates import clock
from tests.travel_agent.repair import test_r13_structured_messages as fixture


class DualEntry(unittest.TestCase):
    setUp = fixture.StructuredMessages.setUp

    def send(self, **body):
        resp = self.client.post(self.messages, json={"client_request_id": uuid4().hex, **body})
        self.assertEqual(resp.status_code, 202, resp.text)
        run = resp.json()["run_id"]
        self.assertEqual(self.client.get(resp.json()["events_url"]).status_code, 200)
        return self.client.get(f"/api/v2/runs/{run}").json()["result"]

    def test_manual_route_and_select_use_no_model_then_ordinary_chat_can_cite_result(self):
        chat = self.client.app.state.chat
        requests = []
        references = []

        async def respond(messages, **kwargs):
            requests.append((messages, kwargs))
            output = {"kind": "answer", "text": "上次查到的驾车路线约15分钟。", "uncertainties": [],
                      "evidence_ids": references}
            return 200, {"choices": [{"finish_reason": "stop",
                                      "message": {"content": json.dumps(output, ensure_ascii=False)}}]}

        with patch.object(chat.model, "turn", new=respond):
            result = self.send(task_request={"task_type": "map_route",
                "parameters": {"origin": "guiyang-north", "destination": "jiaxiu-entry", "mode": "car"}})
            group = result["result"]
            card = group["cards"][0]
            references.extend(result["evidence_ids"])
            self.assertTrue(references)
            self.assertEqual(requests, [])
            selected = self.send(text="选择路线", result_action={"action": "select",
                "query_id": group["query_id"], "candidate_id": card["candidate_id"]})
            self.assertEqual(selected["result"]["kind"], "query_selection")
            self.assertEqual(requests, [])
            answer = self.send(text="解释一下刚才手动查到的驾车结果。")
        self.assertEqual(len(requests), 1)
        prompt, offered = requests[0]
        self.assertIn("manual_query_groups", prompt[0]["content"])
        self.assertIn(card["candidate_id"], prompt[0]["content"])
        self.assertIn("displayed_order", prompt[0]["content"])
        self.assertNotIn("search_flights", {x["function"]["name"] for x in offered.get("tools", [])})
        self.assertEqual(answer["evidence_ids"], references)
        self.assertEqual([row["tool"] for row in self.fixtures.business], ["route"])

    def test_manual_hotel_list_is_available_in_order_without_selection(self):
        chat = self.client.app.state.chat
        requests = []
        reply_refs = []
        payload = {"task_type": "hotel_search", "parameters": {
            "place_id": "guiyang", "check_in": (clock().date() + timedelta(days=1)).isoformat(),
            "nights": 1, "rooms": 1, "adults": 2}}

        async def respond(messages, **kwargs):
            requests.append(messages[0]["content"])
            return 200, {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
                {"kind": "answer", "text": "这是上次查询的住宿参考。", "uncertainties": [],
                 "evidence_ids": reply_refs})}}]}

        with patch.object(chat.model, "turn", new=respond):
            result = self.send(task_request=payload)
            self.assertEqual(result["result"]["kind"], "structured_task", result["assistant_text"])
            self.assertEqual(requests, [])
            cards = result["result"]["cards"]
            self.assertTrue(cards)
            reply_refs.extend(result["evidence_ids"])
            answer = self.send(text="刚才手动得到的住宿结果有哪些？")
        self.assertEqual(len(requests), 1)
        self.assertIn(cards[0]["candidate_id"], requests[0])
        self.assertIn('"displayed_order": 1', requests[0])
        self.assertEqual(answer["evidence_ids"], reply_refs)

    def test_confirmed_map_point_and_manual_route_do_not_cross_to_new_trip(self):
        chat = self.client.app.state.chat
        options = self.client.get("/api/v2/chat/task-options").json()["places"]
        place = next(item for item in options if item["id"] == "jiaxiu-entry")
        coordinates = place["coordinates"]
        snapshot = self.client.get(f"/api/v2/conversations/{self.cid}/state").json()
        requests = []
        old_ref = []

        async def respond(messages, **kwargs):
            requests.append(messages)
            prompt = messages[0]["content"]
            if len(requests) == 1:
                self.assertIn('"confirmed_map_points"', prompt)
                self.assertIn('"manual_query_groups"', prompt)
                self.assertIn(old_ref[0], prompt)
                scope, _ = json.JSONDecoder().raw_decode(prompt.split("下列范围由服务端绑定：", 1)[1])
                args = {"base_version": scope["base_version"], "operations": [{
                    "op": "start_trip", "source_message_id": scope["source_message_id"],
                    "quote": "另开一趟旅行", "semantic_status": "explicit_statement",
                }]}
                return self.fixtures.tool("apply_memory_patch", args)
            self.assertNotIn('"confirmed_map_points"', prompt)
            self.assertNotIn('"manual_query_groups"', prompt)
            self.assertNotIn(old_ref[0], prompt)
            receipt = next(row for row in messages if row["role"] == "tool")
            self.assertIn(old_ref[0], json.loads(receipt["content"])["invalidated_evidence_ids"])
            self.assertNotIn("浮玉桥南端步行口", json.dumps(messages, ensure_ascii=False))
            return 200, {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
                {"kind": "answer", "text": "现在是另一趟旅行。", "uncertainties": [],
                 "evidence_ids": []}, ensure_ascii=False)}}]}

        with patch.object(chat.model, "turn", new=respond):
            changed = self.client.patch(f"/api/v2/conversations/{self.cid}/state/map-selection",
                headers={"If-Match": f'"{snapshot["version"]}"'}, json={
                    "origin": None, "destination": {
                        "source": "catalog", "label": place["label"], "address": place["address"],
                        "point_id": place["id"], "latitude": coordinates["latitude"],
                        "longitude": coordinates["longitude"], "coordinate_system": coordinates["system"],
                    }, "active_point_id": place["id"],
                })
            self.assertEqual(changed.status_code, 200, changed.text)
            earlier = self.send(task_request={"task_type": "map_route",
                "parameters": {"origin": "guiyang-north", "destination": "jiaxiu-entry", "mode": "car"}})
            old_ref.extend(earlier["evidence_ids"])
            self.assertTrue(old_ref)
            self.assertEqual(requests, [])
            started = self.send(text="另开一趟旅行。")
        self.assertEqual(len(requests), 2)
        self.assertIn("memory_commit", started["trace"], started)
        self.assertEqual(started["trace"]["memory_commit"]["status"], "committed")
        latest = self.client.get(f"/api/v2/conversations/{self.cid}/state").json()
        self.assertNotEqual(latest["trip_context_id"], snapshot.get("trip_context_id", 1))
        self.assertIsNone(latest["map_selection"]["destination"])
