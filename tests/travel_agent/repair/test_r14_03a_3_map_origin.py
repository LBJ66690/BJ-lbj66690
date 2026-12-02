from unittest import TestCase
from unittest.mock import patch

from starlette.responses import Response
from starlette.testclient import TestClient

from backend import map_workspace


class MapOriginTests(TestCase):
    def setUp(self):
        async def chat(scope, receive, send):
            await Response("chat-app")(scope, receive, send)

        self.client = TestClient(map_workspace.MapOrigin(chat, 8412, lambda: None),
                                 base_url="http://localhost:8412")

    def test_host_routes_are_disjoint(self):
        self.assertEqual(self.client.get("/chat", headers={"Host": "127.0.0.1:8412"}).text, "chat-app")
        self.assertEqual(self.client.get("/chat").status_code, 404)
        self.assertEqual(self.client.post("/api/v2/trips", json={}).status_code, 405)
        self.assertEqual(self.client.get("/static/tasks/map/frame.js").status_code, 404)

    def test_only_isolated_frame_permits_eval(self):
        response = self.client.get("/map-frame")
        self.assertEqual(response.status_code, 200)
        policy = response.headers["Content-Security-Policy"]
        self.assertIn("frame-ancestors http://127.0.0.1:8412", policy)
        self.assertIn("'unsafe-eval'", policy)
        self.assertNotIn("'unsafe-inline'", policy)
        self.assertIn("https://webrd04.is.autonavi.com/appmaptile", policy)
        parent = map_workspace.workbench_page(8412).headers["Content-Security-Policy"]
        self.assertIn("frame-src http://localhost:8412", parent)
        self.assertNotIn("'unsafe-eval'", parent)

    def test_proxy_requires_fresh_grant_and_bounded_same_origin_request(self):
        grant = map_workspace.make_grant()
        path = f"/{grant}/_AMapService/v3/log/init"
        same_origin = {"Sec-Fetch-Site": "same-origin"}
        self.assertEqual(self.client.get(path).status_code, 403)
        self.assertEqual(self.client.get(f"/{grant}/_AMapService/v3/place/text", headers=same_origin).status_code, 404)
        self.assertEqual(self.client.get(path + "?a=" + "x" * 8192, headers=same_origin).status_code, 403)
        self.assertEqual(self.client.get(path.replace("/", "/0", 1), headers=same_origin).status_code, 403)
        with patch.object(map_workspace.map_sdk, "forward", return_value=Response("ok")) as forward:
            result = self.client.get(path, headers=same_origin)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.headers["Cross-Origin-Resource-Policy"], "same-origin")
            self.assertEqual(forward.call_args.args[1], "v3/log/init")
        with patch.object(map_workspace.time, "time", return_value=100):
            expires = map_workspace.make_grant()
        expired_path = f"/{expires}/_AMapService/v3/log/init"
        self.assertEqual(self.client.get(expired_path, headers=same_origin).status_code, 403)
