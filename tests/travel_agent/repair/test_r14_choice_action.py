"""Authenticated, versioned selections of server-provided chat candidates."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from backend import agent_storage
from backend.agent.chat_choices import choice_prompt
from backend.agent.knowledge import PLACE_NAME
from backend.agent_service import ChatService
from backend.app import create_service
from tests.travel_agent.form_client import FormTestClient


class ChoiceAction(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        origin = "http://127.0.0.1:8769"

        async def startup(chat):
            return chat

        self.enterContext(patch.object(ChatService, "__aenter__", startup))
        self.app = create_service(directory, 8769)
        self.client = self.enterContext(FormTestClient(self.app, base_url=origin, headers={"Origin": origin}))
        self.register(self.client)
        self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]
        self.route = f"/api/v2/conversations/{self.cid}"
        self.repo = self.app.state.chat.repo
        with self.repo.connection() as db:
            self.owner = db.execute("SELECT owner_id FROM conversations WHERE id=?", (self.cid,)).fetchone()[0]

    def register(self, client):
        account = client.post("/api/v2/auth/register", json={
            "username": "choice-" + uuid4().hex[:12], "password": uuid4().hex})
        self.assertEqual(account.status_code, 200)
        client.headers["X-CSRF-Token"] = account.json()["csrf_token"]

    def seed_choice(self, expires=None):
        run, _, _ = agent_storage.start(self.repo, self.owner, self.cid, uuid4().hex, "总预算3000元。")
        options = [{"id": "entry-east", "label": "同名入口", "region": "东区"},
                   {"id": "entry-west", "label": "同名入口", "region": "西区"}]
        expires = expires or (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        packet = choice_prompt(run, {"model": [], "tools": []}, PLACE_NAME, options, expires)
        agent_storage.finish(self.repo, self.owner, run, "needs_input", packet)
        return run

    def test_exact_choice_selects_same_named_second_item_and_retries_once(self):
        origin = self.seed_choice()
        discussion, _, _ = agent_storage.start(self.repo, self.owner, self.cid, uuid4().hex, "我想先比较两处入口。")
        agent_storage.finish(self.repo, self.owner, discussion, "completed",
                             {"assistant_text": "两个入口都可以继续选择。", "result": {"kind": "answer"}})
        version = self.client.get(self.route + "/state").json()["version"]
        headers = {"If-Match": f'"{version}"'}
        body = {"text": "选择第一项，预算改成9000元。", "entry_point": "controlled_action",
                "client_request_id": uuid4().hex,
                "choice_action": {"run_id": origin, "candidate_id": "entry-west"}}
        posted = self.client.post(self.route + "/messages", headers=headers, json=body)
        self.assertEqual(posted.status_code, 202, posted.text)
        run = posted.json()["run_id"]
        self.assertEqual(self.client.get(f"/api/v2/runs/{run}/events").status_code, 200)
        result = self.client.get(f"/api/v2/runs/{run}").json()
        self.assertEqual(result["result"]["result"]["place"]["id"], "entry-west")
        self.assertFalse(result["can_regenerate"])
        self.assertEqual(self.client.post(f"/api/v2/runs/{run}/regenerate",
                                         json={"client_request_id": uuid4().hex}).status_code, 409)
        self.assertEqual(self.client.post(self.route + "/messages", headers=headers, json=body).json(), posted.json())
        state = self.client.get(self.route + "/state").json()
        self.assertEqual(state["waiting_choice"]["selected_id"], "entry-west")
        self.assertEqual(state["waiting_choice"]["consumed_by"], run)
        self.assertEqual(state["slots"]["budget_yuan"]["value"], 3000)
        history = self.client.get(self.route + "/messages").json()["items"]
        self.assertIn("选择同名入口（西区）", [row["content"] for row in history])
        self.assertNotIn(body["text"], [row["content"] for row in history])
        conflicting = {**body, "choice_action": {**body["choice_action"], "candidate_id": "entry-east"}}
        self.assertEqual(self.client.post(self.route + "/messages", headers=headers, json=conflicting).status_code, 409)

    def test_expired_stale_or_cross_conversation_choice_does_not_create_message(self):
        expires = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
        origin = self.seed_choice(expires)
        state = self.client.get(self.route + "/state").json()
        payload = {"text": "点选", "client_request_id": uuid4().hex,
                   "choice_action": {"run_id": origin, "candidate_id": "entry-west"}}
        self.assertEqual(self.client.post(self.route + "/messages", json=payload).status_code, 422)
        stale = {"If-Match": f'"{state["version"] - 1}"'}
        self.assertEqual(self.client.post(self.route + "/messages", headers=stale, json=payload).status_code, 409)
        version = {"If-Match": f'"{state["version"]}"'}
        self.assertEqual(self.client.post(self.route + "/messages", headers=version, json=payload).status_code, 409)
        other = self.client.post("/api/v2/conversations", json={}).json()["id"]
        self.assertEqual(self.client.post(f"/api/v2/conversations/{other}/messages",
                                          headers={"If-Match": '"0"'}, json=payload).status_code, 409)
        self.client.cookies.clear()
        self.client.headers.pop("X-CSRF-Token")
        self.register(self.client)
        self.assertEqual(self.client.post(self.route + "/messages", headers=version, json=payload).status_code, 404)
        rows = agent_storage.messages(self.repo, self.owner, self.cid, 20, None)["items"]
        self.assertEqual(sum(row["role"] == "user" for row in rows), 1)

    def test_bare_numeric_answer_does_not_consume_waiting_choice(self):
        source = self.seed_choice()
        ask, _, _ = agent_storage.start(self.repo, self.owner, self.cid, uuid4().hex, "还需要确认什么？")
        agent_storage.finish(self.repo, self.owner, ask, "needs_input", {
            "assistant_text": "几位成人？", "result": {"kind": "clarification", "field": "adults"}})
        run, _, snapshot = agent_storage.start(self.repo, self.owner, self.cid, uuid4().hex, "2")
        self.assertIsNone(snapshot["choice_index"])
        self.assertEqual(snapshot["state"]["slots"]["adults"]["value"], 2)
        self.assertEqual(snapshot["state"]["waiting_choice"]["status"], "waiting")
        agent_storage.finish(self.repo, self.owner, run, "completed", {
            "assistant_text": "已记录两人。", "result": {"kind": "answer"}})
        version = self.client.get(self.route + "/state").json()["version"]
        payload = {"text": "第二项", "client_request_id": uuid4().hex,
                   "choice_action": {"run_id": source, "candidate_id": "entry-west"}}
        response = self.client.post(self.route + "/messages", headers={"If-Match": f'"{version}"'}, json=payload)
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(self.client.get(self.route + "/state").json()["waiting_choice"]["selected_id"], "entry-west")

    def test_http_regeneration_reads_source_time_and_budget_without_duplicate_run(self):
        prompts = []

        async def turn(messages, **_options):
            prompts.append(messages)
            payload = {"kind": "answer", "text": "可以按这趟条件继续讨论。",
                       "evidence_ids": [], "uncertainties": []}
            if len(prompts) <= 2:
                marker = "下列范围由服务端绑定："
                scope, _ = json.JSONDecoder().raw_decode(messages[0]["content"].split(marker, 1)[1])
                facts = ([("travelers_total", 2, "我们两个人"), ("budget_yuan", 3000, "总预算3000元")]
                         if len(prompts) == 1 else [("travelers_total", 3, "这次三个人"),
                                                    ("budget_yuan", 6000, "总预算改成6000元")])
                status = "explicit_statement" if len(prompts) == 1 else "explicit_correction"
                payload["memory_patch"] = {"base_version": scope["base_version"], "operations": [
                    {"op": "set", "field": field, "value": value, "quote": quote,
                     "semantic_status": status, "source_message_id": scope["source_message_id"]}
                    for field, value, quote in facts
                ]}
            text = json.dumps(payload, ensure_ascii=False)
            return 200, {"choices": [{"finish_reason": "stop", "message": {"content": text}}]}

        self.app.state.chat.model = SimpleNamespace(turn=turn)

        def post(question):
            response = self.client.post(self.route + "/messages",
                                       json={"text": question, "client_request_id": uuid4().hex})
            self.assertEqual(response.status_code, 202, response.text)
            receipt = response.json()
            self.assertEqual(self.client.get(receipt["events_url"]).status_code, 200)
            return receipt

        original = "我们两个人。总预算3000元。明天看贵阳天气。"
        dec3 = datetime(2026, 12, 3, 1, tzinfo=timezone.utc)
        dec4 = datetime(2026, 12, 4, 1, tzinfo=timezone.utc)
        with patch.object(agent_storage, "travel_clock", return_value=dec3):
            first = post(original)
        with patch.object(agent_storage, "travel_clock", return_value=dec4):
            post("这次三个人。总预算改成6000元。")
            endpoint = f"/api/v2/runs/{first['run_id']}/regenerate"
            envelope = {"client_request_id": uuid4().hex}
            regenerated = self.client.post(endpoint, json=envelope).json()
            self.assertEqual(self.client.get(regenerated["events_url"]).status_code, 200)
            self.assertEqual(self.client.post(endpoint, json=envelope).json(), regenerated)
        self.assertEqual(len(prompts), 3)
        self.assertIn('"value": 3000', prompts[-1][0]["content"])
        self.assertNotIn('"value": 6000', prompts[-1][0]["content"])
        self.assertFalse(any("总预算改成6000元" in row["content"] for row in prompts[-1]))
        self.assertEqual(prompts[-1][-1]["content"], original)
        self.assertIn("2026-12-04", prompts[-1][0]["content"])
        state = self.client.get(self.route + "/state").json()
        self.assertEqual(state["slots"]["budget_yuan"]["value"], 6000)
        self.assertEqual(state["slots"]["travelers_total"]["value"], 3)
        history = self.client.get(self.route + "/messages").json()["items"]
        self.assertEqual(sum(row["content"] == original and row["role"] == "user" for row in history), 1)
