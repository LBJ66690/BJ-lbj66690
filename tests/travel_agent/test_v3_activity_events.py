"""Verify that public activity events expose only safe, human-readable labels."""
import unittest

from backend.agent_storage import public_run_event


class PublicActivity(unittest.TestCase):
    def test_disclosure_events_project_just_backend_labels(self):
        payload = {"capability_id": "map.route", "skill_id": "S1", "status": "ok",
                   "label": "must not trust provider text", "schema_hash": "private-schema",
                   "arguments": {"access_token": "private-token"}, "bytes": 100}
        cases = {
            "capability.discovered": "已发现路线查询能力",
            "tool.schema.exposed": "已加载路线查询能力",
            "skill.read.started": "正在读取旅行规程",
            "skill.read.finished": "已读取旅行规程",
            "observation.page.read": "已展开更多查询资料",
            "answer.completed": "答复已整理",
        }
        for kind, label in cases.items():
            with self.subTest(kind=kind):
                event = {"seq": 10, "run_id": "test-run", "type": kind, "payload": payload}
                visible = public_run_event(event)
                self.assertIsNotNone(visible)
                self.assertEqual(visible, {**event, "payload": {"label": label}})

    def test_unknown_capability_gets_a_generic_label_without_its_id(self):
        visible = public_run_event({"type": "tool.schema.exposed", "payload": {
            "capability_id": "unknown.private.capability",
        }})
        self.assertEqual(visible["payload"], {"label": "已加载旅行能力"})

    def test_failed_skill_read_does_not_claim_success(self):
        visible = public_run_event({"type": "skill.read.finished", "payload": {
            "status": "failed", "reason": "raw internal path",
        }})
        self.assertEqual(visible["payload"], {"label": "旅行规程暂不可读"})
