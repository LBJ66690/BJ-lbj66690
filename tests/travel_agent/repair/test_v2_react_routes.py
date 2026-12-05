"""V2-06C/D same-origin routes and compatible optional query arguments."""
from datetime import datetime, timezone
from pathlib import Path
import unittest
from uuid import uuid4

import test_r04_conditions as cases


class ReactChatRoutes(unittest.TestCase):
    setUp = cases.fixture.setUp
    discover = cases.fixture.discover
    provider = cases.fixture.provider
    answer = cases.fixture.answer
    model_packet = staticmethod(cases.fixture.model_packet)

    def test_default_routes_to_react_and_keeps_explicit_legacy_bookmarks(self):
        response = self.client.get("/", follow_redirects=False)
        self.assertEqual(response.status_code, 307)
        self.assertEqual(response.headers["location"], "/chat/react")
        self.assertIn('id="root"', self.client.get("/").text)
        for url in ("/chat", "/chat/legacy", f"/chat?conversation={self.cid}&tool=rail", "/chat?edition=original"):
            response = self.client.get(url, follow_redirects=False)
            self.assertEqual(response.status_code, 200)
            self.assertIn('id="auth-username"', response.text)

    def test_react_shell_assets_and_non_ui_404(self):
        dist = Path(__file__).resolve().parents[3] / "frontend" / "react-app" / "dist"
        self.assertTrue((dist / "index.html").is_file(), "run npm run build in frontend/react-app")
        response = self.client.get("/chat/react")
        self.assertEqual(response.status_code, 200)
        self.assertIn('id="root"', response.text)
        self.assertIn("script-src 'self'", response.headers["content-security-policy"])
        self.assertEqual(self.client.get("/chat/react/c/" + self.cid).text, response.text)
        self.assertIn(f"frame-src http://localhost:{self.client.base_url.port}", response.headers["content-security-policy"])
        for kind in ("rail", "flight", "hotel", "map", "itinerary"):
            self.assertEqual(self.client.get(f"/chat/react/c/{self.cid}/workbench/{kind}").text, response.text)
        asset = next((dist / "assets").glob("*.js"))
        self.assertEqual(self.client.get("/static/react-chat/assets/" + asset.name).status_code, 200)
        for url in ("/chat/react/unknown", f"/chat/react/c/{self.cid}/workbench/unknown",
                    "/static/react-chat/assets/missing.js", "/api/v2/absent"):
            self.assertEqual(self.client.get(url).status_code, 404, url)

    def test_activity_pagination_keeps_creation_order_available(self):
        created = self.client.post("/api/v2/conversations", json={"title":"较新但尚未提问"}).json()["id"]
        with self.chat.repo.transaction() as db:
            db.execute("INSERT INTO messages(id, conversation_id, role, content, created_at) VALUES (?, ?, 'user', ?, ?)",
                       (uuid4().hex, self.cid, "旧会话新活动", datetime.now(timezone.utc).isoformat()))
        default = self.client.get("/api/v2/conversations?limit=1").json()
        self.assertEqual(default["items"][0]["id"], created)
        recent = self.client.get("/api/v2/conversations?limit=1&order=activity").json()
        self.assertEqual(recent["items"][0]["id"], self.cid)
        self.assertTrue(recent["items"][0]["last_message_at"])
        second = self.client.get("/api/v2/conversations?limit=1&order=activity&cursor=" + recent["next_cursor"]).json()
        self.assertEqual(second["items"][0]["id"], created)

    def test_uncertain_request_can_find_only_its_own_run(self):
        request_id = uuid4().hex
        message_url = f"/api/v2/conversations/{self.cid}"
        response = self.client.post(message_url + "/messages", json={
            "text": "贵阳适合逛老街吗？", "client_request_id": request_id,
        })
        self.assertEqual(response.status_code, 202, response.text)
        run_id = response.json()["run_id"]
        found = self.client.get(message_url + "/runs?limit=1&client_request_id=" + request_id)
        self.assertEqual([row["run_id"] for row in found.json()["items"]], [run_id])
        self.assertEqual(self.client.get(message_url + "/runs?client_request_id=unknown").json(), {"items":[]})

