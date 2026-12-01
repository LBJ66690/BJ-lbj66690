"""A damaged procedure must not take unrelated chat capabilities offline."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import test_r05_skills as base
from backend.skills.registry import PROJECT_ROOT, RegistryError, load_registry


class IsolatedSkills(unittest.TestCase):
    discover = base.SkillChat.discover
    provider = base.SkillChat.provider
    ask = base.SkillChat.ask
    session_state = base.SkillChat.session_state
    model_packet = staticmethod(base.SkillChat.model_packet)
    answer = base.SkillChat.answer

    def setUp(self):
        base.SkillChat.setUp(self)
        root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "skills"
        shutil.copytree(PROJECT_ROOT / "skills", root)
        self.enterContext(patch("backend.skills.registry.PROJECT_ROOT", root.parent))
        self.root = root

    def weather(self):
        return ("weather_forecast", {"place": "贵阳", "date": base.DAY})

    def test_missing_document_isolated(self):
        (self.root / "S1" / "SKILL.md").unlink()
        with self.assertRaises(RegistryError):
            load_registry()
        self.sequence = [self.weather()]
        result = self.ask("查明天贵阳天气。")["result"]
        self.assertIn("℃", result["assistant_text"])
        response = self.client.get("/api/v2/chat/capabilities").json()
        self.assertTrue(response["degraded"])
        rows = {r["id"]: r for r in response["skills"]}
        self.assertFalse(rows["S1"]["readable"])
        self.assertTrue(rows["S5"]["readable"])

    def test_unreadable_requested_body_yields_tool_error(self):
        (self.root / "S5" / "SKILL.md").write_bytes(b"\xff\xff")
        self.sequence = [("read_skill", {"skill_id": "S5"}), self.weather()]
        result = self.ask("查明天贵阳天气。")["result"]
        self.assertEqual(self.readbacks["step-0"], {"status": "error", "code": "skills.document_unreadable"})
        self.assertIn("℃", result["assistant_text"])
        self.assertEqual(result["trace"]["loaded_skill_ids"], [])
        self.assertTrue(result["evidence_ids"])

    def test_bad_manifest_disables_only_skills(self):
        (self.root / "manifest.json").write_text("{}", encoding="utf-8")
        self.sequence = [self.weather()]
        result = self.ask("查明天贵阳天气。")["result"]
        self.assertIn("℃", result["assistant_text"])
        self.assertNotIn("read_skill", self.offered)
        response = self.client.get("/api/v2/chat/capabilities").json()
        self.assertTrue(response["degraded"])
        self.assertEqual(response["skills"], [])
