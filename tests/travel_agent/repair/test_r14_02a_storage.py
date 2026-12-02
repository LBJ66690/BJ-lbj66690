"""Focused storage regressions for the R14-02A receipt and existing v4 rows."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from starlette.testclient import TestClient

from backend import agent_storage
from backend.app import create_service


TASK = {"task_type": "flight_search", "parameters": {
    "origin": "上海", "destination": "贵阳", "depart_date": "2026-12-04",
    "adults": 2, "cabin": "economy", "currency": "CNY", "max_results": 3, "nonstop": True}}


class TaskReceiptStorage(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {"MAAS_API_KEY": " ", "RADEON_API_KEY": " "}))
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_service(directory, 8772)
        origin = "http://127.0.0.1:8772"
        self.client = self.enterContext(TestClient(self.app, base_url=origin, headers={"Origin": origin}))
        account = self.client.post("/api/v2/auth/register",
                                   json={"username": "r14storage", "password": uuid4().hex})
        self.assertEqual(account.status_code, 200)
        self.client.headers["X-CSRF-Token"] = account.json()["csrf_token"]
        self.owner = self.client.get("/api/v2/auth/me").json()["id"]
        self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]
        self.route = f"/api/v2/conversations/{self.cid}"
        self.repo = self.app.state.application.repository

    def test_running_legacy_row_blocks_submission_and_stays_readable(self):
        legacy, _, _ = agent_storage.start(self.repo, self.owner, self.cid, "legacy-request", "旧航班任务",
                                           task_request=TASK)
        route = self.route + "/messages"
        context = self.client.get(self.route + "/state", params={"form_type": "flight_search"}).json()["form_context"]
        body = {"client_request_id": "new-request", "entry_point": "frontend_form", "task_request": TASK}
        headers = {"X-Task-Form": context["token"], "If-Match": '"%d"' % context["version"]}
        self.assertEqual(self.client.post(route, json=body, headers=headers).status_code, 409)
        self.assertEqual(agent_storage.finish(self.repo, self.owner, legacy, "completed",
                                              {"assistant_text": "旧结果", "result": {}}), "completed")
        item = self.client.get("/api/v2/runs/" + legacy).json()
        self.assertEqual(item["result"]["assistant_text"], "旧结果")
        self.assertNotIn("task_snapshot", item)
        with self.repo.connection() as db:
            options = db.execute("SELECT request_options FROM runs WHERE id=?", (legacy,)).fetchone()
            self.assertEqual(json.loads(options["request_options"])["task_request"], TASK)
            self.assertEqual(db.execute("SELECT count(*) FROM runs").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 4)

    def test_grant_cannot_be_reused_for_another_type_or_conversation(self):
        context = self.client.get(self.route + "/state", params={"form_type": "flight_search"}).json()["form_context"]
        headers = {"X-Task-Form": context["token"], "If-Match": '"%d"' % context["version"]}
        other_cid = self.client.post("/api/v2/conversations", json={}).json()["id"]
        body = {"client_request_id": "scoped", "entry_point": "frontend_form", "task_request": TASK}
        for cid, task in ((other_cid, TASK), (self.cid, {
                "task_type": "map_route", "parameters": {"origin": "guiyang-north",
                                                        "destination": "jiaxiu-entry", "mode": "walk"}})):
            with self.subTest(conversation=cid, task=task["task_type"]):
                response = self.client.post(f"/api/v2/conversations/{cid}/messages",
                                            json={**body, "task_request": task}, headers=headers)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json()["error"]["code"], "TASK_FORM_REQUIRED")
        self.assertEqual(self.client.get(self.route + "/runs").json()["items"], [])
