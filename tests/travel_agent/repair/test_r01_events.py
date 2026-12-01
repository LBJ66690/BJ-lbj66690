"""R01 event checks through the authenticated message and evidence APIs."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "m20"))
import test_chat_p1 as fixture

from backend.config import RuntimeSettings
from backend.providers.radeon import RadeonError
from backend.tools.registry import MCPRegistryError


SECRET = "r01-credential-that-must-not-appear"


class EventTests(unittest.TestCase):
    setUp = fixture.TouristChat.setUp
    ask = fixture.TouristChat.ask
    answer = fixture.TouristChat.answer
    discover = fixture.TouristChat.discover

    def test_t01_09_injected_errors_do_not_leak_credentials(self):
        self.chat.settings = RuntimeSettings.load(self.chat.project, environ={"MAAS_API_KEY": SECRET})
        self.chat.registry.call.side_effect = MCPRegistryError("business", reason="Bearer " + SECRET)
        fallback = self.chat.model.turn.side_effect
        def respond(messages, **options):
            if any(row["role"] == "tool" for row in messages):
                raise RadeonError("invalid_response " + SECRET)
            return fallback(messages, **options)
        self.chat.model.turn.side_effect = respond
        run = self.ask("明天从上海到贵阳的高铁票价")
        exported = self.client.get(f"/api/v2/runs/{run['run_id']}/events").text + json.dumps(run)
        self.assertNotIn(SECRET, exported)
        self.assertNotIn("Traceback", run["result"]["assistant_text"])

    def test_t01_10_success_and_failure_have_locatable_events(self):
        async def provider(alias, args):
            if alias == "get-station-code-by-names":
                return {"上海虹桥": {"station_code": "AOH"}, "贵阳北": {"station_code": "KQW"}}
            return {"result": []}
        self.chat.registry.call.side_effect = provider
        run = self.ask("明天从上海到贵阳的高铁票价")
        event = self.client.get(f"/api/v2/runs/{run['run_id']}/events").text
        for name in ("config.loaded", "catalog.discovered", "model.started", "model.responded",
                     "tool.started", "tool.finished"):
            self.assertIn(name, event)
        self.assertIn("schema_sha256", event)
        self.assertIn('"status":"FAIL"', event)
        self.assertIn('"http_status":200', event)
