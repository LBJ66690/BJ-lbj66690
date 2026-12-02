"""The authenticated map bootstrap returns only the browser key; map secrets stay server-side."""
import json
from html.parser import HTMLParser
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
        self.assertEqual(public, {"enabled": True, "browser_key": self.key, "service_host": "/_AMapService", "api_version": "2.0"})
        html = _chat_page(self.settings)
        self.assertNotIn(self.secret.encode(), html.body)
        self.assertNotIn(self.key.encode(), html.body)
        policy = html.headers["content-security-policy"]
        self.assertIn("https://webapi.amap.com", policy)
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertNotIn("'unsafe-eval'", policy)
        self.assertNotIn("*", policy)
        self.assertIn(self.secret, self.settings.credential_values())

    def test_chat_scripts_remain_external_under_map_csp(self):
        class ScriptAudit(HTMLParser):
            def __init__(self):
                super().__init__()
                self.scripts = []
                self.meta_csp = False

            def handle_starttag(self, tag, attrs):
                values = dict(attrs)
                if tag == "script":
                    self.scripts.append(values.get("src"))
                if tag == "meta" and values.get("http-equiv", "").lower() == "content-security-policy":
                    self.meta_csp = True

        for settings in (None, self.settings):
            with self.subTest(configured=settings is not None):
                response = _chat_page(settings)
                policies = response.headers.getlist("content-security-policy")
                self.assertEqual(len(policies), 1)
                directives = dict((name, values) for name, *values in
                                  (part.split() for part in policies[0].split(";") if part.strip()))
                for name in ("script-src", "script-src-elem", "script-src-attr"):
                    sources = directives.get(name, directives["script-src"])
                    self.assertFalse(set(sources) & {"'unsafe-eval'", "'unsafe-inline'", "*", "https:"})
                document = ScriptAudit()
                document.feed(response.body.decode("utf-8"))
                self.assertEqual(document.scripts, [
                    "/static/tasks/task-home.js", "/static/shared/travel_result.js", "/static/chat.js"])
                self.assertFalse(document.meta_csp)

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

    def test_proxy_diagnostic_codes(self):
        path, origin = "v3/log/init", "http://127.0.0.1:8769/"
        self.assertEqual(map_sdk.forward(None, path, {}, origin).headers["x-amap-error"], "missing_browser_key")
        only_key = RuntimeSettings({map_sdk.KEY_NAME: self.key}, {})
        self.assertEqual(map_sdk.forward(only_key, path, {}, origin).headers["x-amap-error"], "missing_security_code")
        with patch("backend.map_sdk.http.client.HTTPSConnection") as connect:
            remote = connect.return_value.getresponse.return_value
            remote.status = 200
            remote.headers = Message()
            remote.headers["Content-Type"] = "application/json"
            for body, code in [(b'{"infocode":"10008"}', "upstream_auth"),
                               (b'not json', "invalid_response"),
                               (b"0" * (map_sdk.MAX_RESPONSE + 1), "response_limit")]:
                remote.read.return_value = body
                answer = map_sdk.forward(self.settings, path, {}, origin)
                self.assertEqual(answer.headers["x-amap-error"], code)
                self.assertEqual(answer.body, b"")
            connect.return_value.request.side_effect = OSError
            self.assertEqual(map_sdk.forward(self.settings, path, {}, origin).headers["x-amap-error"],
                             "upstream_network")

    def test_search_catalog_keeps_real_coordinate_provenance(self):
        opts = task_options()
        rows = {row["id"]: row for row in opts["map_places"]}
        self.assertIsNone(rows["jiaxiulou"]["coordinates"])
        point = rows["jiaxiu-entry"]
        self.assertEqual((point["kind"], point["parent_id"]), ("entrance", "jiaxiulou"))
        self.assertEqual(point["coordinates"]["system"], "WGS84")
        self.assertTrue(point["coordinates"]["source_url"].startswith("https://"))
        self.assertTrue(all(rows[p["id"]]["coordinates"] for p in opts["places"]))
