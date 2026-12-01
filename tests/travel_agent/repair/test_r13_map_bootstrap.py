"""The authenticated map bootstrap returns only the browser key; map secrets stay server-side."""
import json
from email.message import Message
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from backend import map_sdk
from backend.app import CHAT_CSP, _chat_page
from backend.config import RuntimeSettings
from backend.structured_tasks import task_options


class MapBootstrap(TestCase):
    def setUp(self):
        self.key, self.secret = uuid4().hex, uuid4().hex
        self.settings = RuntimeSettings({map_sdk.KEY_NAME: self.key, map_sdk.SECRET_NAME: self.secret}, {})

    def test_credentials_and_conditional_policy(self):
        self.assertEqual(map_sdk.public_config(None), {"enabled": False})
        for values in ({"AMAP_KEY": self.key},
                       {map_sdk.KEY_NAME: self.key},
                       {"VARIFLIGHT_API_KEY": self.key, map_sdk.KEY_NAME: self.key, map_sdk.SECRET_NAME: self.secret},
                       {"AMAP_KEY": self.key, map_sdk.KEY_NAME: self.key, map_sdk.SECRET_NAME: self.secret}):
            config = RuntimeSettings(values, {})
            self.assertEqual(map_sdk.public_config(config), {"enabled": False})
            self.assertEqual(_chat_page(config).headers["content-security-policy"], CHAT_CSP)
        public = map_sdk.public_config(self.settings)
        self.assertEqual(public, {"enabled": True, "browser_key": self.key, "service_host": "/_AMapService"})
        html = _chat_page(self.settings)
        self.assertNotIn(self.secret.encode(), html.body)
        self.assertNotIn(self.key.encode(), html.body)
        policy = html.headers["content-security-policy"]
        self.assertIn("script-src 'self' https://webapi.amap.com;", policy)
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertNotIn("unsafe-eval", policy)
        self.assertNotIn("*", policy)
        self.assertIn(self.secret, self.settings.credential_values())

    def test_proxy_enforces_host_scope_and_hides_credentials(self):
        with patch("backend.map_sdk.http.client.HTTPSConnection") as connect:
            origin = "http://127.0.0.1:8769/"
            for path, args, status in [
                ("v5/direction/driving", {}, 404), ("v3/log/init", {"key": "other"}, 400),
                ("v3/log/init", {"jscode": "different"}, 400),
                ("v3/log/init", {"callback": "invalid callback"}, 400),
            ]:
                self.assertEqual(map_sdk.forward(self.settings, path, args, origin).status_code, status)
            connect.assert_not_called()
            remote = connect.return_value.getresponse.return_value
            remote.status = 200
            remote.headers = Message()
            remote.headers["Content-Type"] = "application/json"
            remote.read.return_value = b'{"ok":true}'
            res = map_sdk.forward(self.settings, "v3/assistant/coordinate/convert", {"locations": "106,26"}, origin)
            self.assertEqual(json.loads(res.body), {"ok": True})
            connect.assert_called_once_with("restapi.amap.com", timeout=8)
            path = connect.return_value.request.call_args.args[1]
            self.assertIn("jscode=" + self.secret, path)
            self.assertIn("key=" + self.key, path)
            self.assertEqual(connect.return_value.request.call_args.kwargs["headers"], {"Referer": origin})
            remote.read.return_value = self.secret.encode()
            self.assertEqual(map_sdk.forward(self.settings, "v3/log/init", {}, origin).status_code, 502)
            remote.status = 302
            self.assertEqual(map_sdk.forward(self.settings, "v3/log/init", {}, origin).status_code, 502)

    def test_search_catalog_keeps_real_coordinate_provenance(self):
        opts = task_options()
        rows = {row["id"]: row for row in opts["map_places"]}
        self.assertIsNone(rows["jiaxiulou"]["coordinates"])
        point = rows["jiaxiu-entry"]
        self.assertEqual((point["kind"], point["parent_id"]), ("entrance", "jiaxiulou"))
        self.assertEqual(point["coordinates"]["system"], "WGS84")
        self.assertTrue(point["coordinates"]["source_url"].startswith("https://"))
        self.assertTrue(all(rows[p["id"]]["coordinates"] for p in opts["places"]))
