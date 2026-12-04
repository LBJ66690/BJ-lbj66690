"""Confirmed budget values retain their original source during discussion."""
import json
import unittest
from uuid import uuid4
from unittest.mock import patch

from backend.agent import memory
from tests.travel_agent.repair import test_r13_structured_messages as chat_fixture


RECORDED = "2026-12-03T09:00:00+08:00"
FOLLOWUP = "2026-12-03T09:01:00+08:00"


class PersistedGroupBudget(unittest.TestCase):
    setUp = chat_fixture.StructuredMessages.setUp

    def test_group_total_survives_discussion_and_changes_only_on_confirmation(self):
        cases = (
            ("我们两个人，这趟全团总预算4000元。帮我记下，告诉我现在全团预算和人均各是多少。", 4000, 0),
            ("先别把预算改成5000元。只解释一下刚才选的步行路线原来预计走多久，不用重查。", 4000, 0),
            ("这次确定改口，全团总预算改成6000元。现在两人一共多少钱、人均多少？", 6000, 2),
        )
        proposals = (
            [("travelers_total", 2, "我们两个人", "explicit_statement"),
             ("budget_yuan", 4000, "这趟全团总预算4000元", "explicit_statement"),
             ("budget_scope", "group", "这趟全团总预算4000元", "explicit_statement")],
            [],
            [("budget_yuan", 6000, "全团总预算改成6000元", "explicit_correction")],
        )
        prompts = []

        async def respond(messages, **_kwargs):
            turn = len(prompts)
            question, _, _ = cases[turn]
            self.assertTrue(any(row["role"] == "user" and row["content"] == question for row in messages))
            scope_text = messages[0]["content"].split("下列范围由服务端绑定：", 1)[1]
            scope, _ = json.JSONDecoder().raw_decode(scope_text)
            packet = {"kind": "answer", "text": "按你明确的条件继续。", "uncertainties": [], "evidence_ids": []}
            if proposals[turn]:
                packet["memory_patch"] = {"base_version": scope["base_version"], "operations": [
                    {"op": "set", "field": field, "value": value, "quote": quote, "semantic_status": status,
                     "source_message_id": scope["source_message_id"]} for field, value, quote, status in proposals[turn]
                ]}
            prompts.append(messages[0]["content"])
            return 200, {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(packet)}}]}

        sources = []
        with patch.object(self.client.app.state.chat.model, "turn", new=respond):
            for turn, (text, total, source_turn) in enumerate(cases):
                posted = self.client.post(self.messages, json={"text": text, "client_request_id": uuid4().hex})
                self.assertEqual(posted.status_code, 202, posted.text)
                events = self.client.get(posted.json()["events_url"])
                self.assertEqual(events.status_code, 200, events.text)
                self.assertNotIn('"memory_patch":{', events.text)
                with self.client.app.state.chat.repo.connection() as db:
                    message = db.execute(
                        "SELECT id, created_at FROM messages WHERE conversation_id=? AND role='user' AND content=?",
                        (self.cid, text),
                    ).fetchone()
                    state = db.execute("SELECT state_json FROM conversation_state WHERE conversation_id=?",
                                       (self.cid,)).fetchone()
                sources.append({"source": "message", "message_id": message["id"], "recorded_at": message["created_at"]})
                slots = json.loads(state["state_json"])["slots"]
                with self.subTest(turn=turn + 1):
                    self.assertEqual(slots["travelers_total"]["value"], 2)
                    for key, value, source in (("budget_yuan", total, source_turn), ("budget_scope", "group", 0)):
                        slot = slots[key]
                        self.assertEqual(slot["value"], value)
                        self.assertTrue(all(slot[field] == expected for field, expected in sources[source].items()))
                        self.assertIn(slot["quote"], cases[source][0])
                        self.assertEqual(slot["semantic_status"],
                                         "explicit_correction" if source else "explicit_statement")
        self.assertEqual(len(prompts), 3)
        self.assertIn("这趟全团总预算4000元", prompts[2])


class ConfirmedBudget(unittest.TestCase):
    def test_discussion_does_not_replace_confirmed_budget_or_provenance(self):
        for text in (
            "先别把预算改成5000",
            "请先别把每人预算改成5000元。",
            "全团预算5000还是6000？",
            "总预算5000元，或者人均6000元？",
            "总预算5000元，还是6000元好？",
            "总预算5000元，6000元也可以。",
            "总预算5000元，总预算6000元，两个备选。",
            "备选有这些：\n1、总预算5000元\n2、换个地方。",
            "总预算5000？",
            "朋友说预算5000元。",
            "朋友说：“不着急，总预算5000元，考虑一下。”",
            "原话是：'周末去，总预算5000元，周日回。'",
            "总预算5000元，或许六千元。",
            "预算可能改成5000元。",
            "总预算5000元，暂定。",
            "总预算5000元，作为备选。",
        ):
            with self.subTest(text=text):
                state = memory.empty_state()
                memory.update(state, 0, "全团预算4000元。", "original", RECORDED, None)
                original = dict(state["slots"])
                memory.update(state, 1, text, "discussion", FOLLOWUP, None)
                self.assertEqual(state["slots"], original)
                self.assertEqual(memory.planner_form(state), {"budget_scope": "group", "budget_fen": 400000})

    def test_no_confirmed_budget_is_invented_from_discussion(self):
        state = memory.empty_state()
        memory.update(state, 0, "先别把预算改成5000。", "discussion", RECORDED, None)
        self.assertNotIn("budget_yuan", state["slots"])
        self.assertNotIn("budget_scope", state["slots"])

    def test_separate_confirmed_input_survives_negative_budget_edit(self):
        state = memory.empty_state()
        memory.update(state, 0, "全团预算4000元。", "original", RECORDED, None)
        memory.update(state, 1, "先别把预算改成5000，改成三天。", "days", FOLLOWUP, None)
        self.assertEqual(memory.planner_form(state),
                         {"budget_fen": 400000, "budget_scope": "group", "days": 3})

    def test_explicit_correction_updates_amount_scope_and_provenance(self):
        state = memory.empty_state()
        memory.update(state, 0, "全团预算4000元。", "original", RECORDED, None)
        memory.update(state, 1, "我们把人均预算改成5000元。", "correction", FOLLOWUP, None)
        self.assertEqual(memory.planner_form(state), {"budget_scope": "person", "budget_fen": 500000})
        for field in ("budget_yuan", "budget_scope"):
            self.assertEqual(state["slots"][field]["source"], "message")
            self.assertEqual(state["slots"][field]["message_id"], "correction")
            self.assertEqual(state["slots"][field]["recorded_at"], FOLLOWUP)

    def test_explicit_from_to_correction_keeps_unmentioned_scope(self):
        state = memory.empty_state()
        memory.update(state, 0, "全团预算4000元。", "original", RECORDED, None)
        scope = state["slots"]["budget_scope"]
        memory.update(state, 1, "预算从4000改为5000元.", "correction", FOLLOWUP, None)
        self.assertEqual(state["slots"]["budget_scope"], scope)
        self.assertEqual(memory.planner_form(state), {"budget_scope": "group", "budget_fen": 500000})

    def test_reported_budget_options_do_not_replace_confirmed_party(self):
        for text in (
            "改成三天。甲说两人预算3000元，乙说四人预算7000元，我还没定",
            "改成三天。甲说两人预算3000元，乙说四人预算7000元",
            "改成三天。朋友说：‘四人预算7000元，也可以去别的地方。’",
            "改成三天，甲说两人预算3000元，乙说四人预算7000元，还没定",
            "改成三天。两人预算3000元或四人预算7000元。",
        ):
            with self.subTest(text=text):
                state = memory.empty_state()
                memory.update(state, 0, "三位成人，总预算4000元。", "original", RECORDED, None)
                original = dict(state["slots"])
                memory.update(state, 1, text, "discussion", FOLLOWUP, None)
                self.assertEqual({key: state["slots"].get(key) for key in original}, original)
                self.assertEqual(state["slots"].get("days", {}).get("value"), 3)

    def test_reported_budget_option_does_not_remove_hypothesis_boundary(self):
        state = memory.empty_state()
        memory.update(state, 0, "如果甲说两人预算3000元，改成三天。", "discussion", RECORDED, None)
        self.assertEqual(state["slots"], {})

    def test_confirmed_budget_corrections_keep_only_the_new_amount(self):
        for text, new_amount in (
            ("不是总预算5000，是总预算6000元", 6000),
            ("不是总预算5000，而是总预算6000元", 6000),
            ("我们从4000元把预算改成5000元", 5000),
        ):
            with self.subTest(text=text):
                state = memory.empty_state()
                memory.update(state, 0, "总预算4000元。", "original", RECORDED, None)
                memory.update(state, 1, text, "correction", FOLLOWUP, None)
                self.assertEqual(memory.planner_form(state), {"budget_scope": "group", "budget_fen": new_amount * 100})
                self.assertEqual(state["slots"]["budget_yuan"]["message_id"], "correction")

    def test_only_bare_answers_fill_pending_party_count(self):
        state = memory.empty_state()
        state["pending_question"] = {"field": "adults"}
        memory.update(state, 0, "选第二项", "selection", RECORDED, None)
        self.assertNotIn("adults", state["slots"])
        self.assertEqual(state["pending_question"], {"field": "adults"})
        memory.update(state, 1, "二。", "answer", FOLLOWUP, None)
        self.assertEqual(state["slots"]["adults"]["value"], 2)

    def test_valid_form_patch_keeps_its_budget_source_despite_a_quoted_example(self):
        state = memory.empty_state()
        patch = memory.clean_patch({"form_version": 0, "changes": {"budget_yuan": 4000, "budget_scope": "group"}})
        memory.update(state, 0, "朋友说：“先看看，总预算5000元，等会再决定。”", "patch", RECORDED, patch)
        self.assertEqual(state["slots"]["budget_yuan"], {
            "value": 4000, "source": "form_patch", "message_id": "patch",
            "recorded_at": RECORDED, "confirmed_input": True,
        })
        self.assertEqual(state["slots"]["budget_scope"]["value"], "group")


if __name__ == "__main__":
    unittest.main()
