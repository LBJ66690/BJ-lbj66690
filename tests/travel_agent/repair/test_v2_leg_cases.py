"""Frozen local knowledge cases through the authenticated chat API."""
import json
from pathlib import Path

from backend.agent.knowledge import KnowledgeBase, NAME as KB_NAME
from backend.tools.capabilities import DISCOVER
from travel_evidence import Material, ToolResult
import test_r07_sources as web


class LocalEvidenceCases(web.WebSourceChat):
    LINK = "https://www.guiyang.gov.cn/reports/huaxi-offline-fixture"
    LEAD = "连接两地的桥叫作杜撰的云鹤桥。"
    ORIGINAL = "资料记载十字街临近花溪河，沿河步行需要注意路面湿滑。"

    @classmethod
    def setUpClass(cls):
        cls.knowledge = KnowledgeBase(Path("data/guizhou_kb_snapshot.json"))
        raw = json.loads(Path("docs/v2/cases/manifest.json").read_text(encoding="utf-8"))
        cls.cases = {case["slot"]: case for case in raw["slots"]}

    def provider(self, name, arguments):
        self.assertEqual(name, web.SEARCH)
        self.assertEqual(arguments, {"search_queries": ["花溪公园 十字街 过河 桥名"]})
        return self.search_result

    def original(self, link):
        self.assertEqual(link, self.LINK)
        return ToolResult("success", Material(link, self.ORIGINAL, self.clock.isoformat(), "live"))

    def call(self, name, identifier, arguments, options):
        self.assertIn(name, {spec["function"]["name"] for spec in options.get("tools") or []})
        return self.model_packet(tool_calls=[{"id": identifier, "type": "function", "function": {
            "name": name, "arguments": json.dumps(arguments, ensure_ascii=False),
        }}])

    def final(self, text, evidence, *, unknown=False):
        return self.model_packet(content=json.dumps({
            "kind": "partial" if unknown else "answer", "text": text,
            "uncertainties": ["桥名待核实"] if unknown else [], "evidence_ids": evidence,
        }, ensure_ascii=False))

    def start_case(self, slot, model):
        case = self.cases[slot]
        self.support = {item["chunk_id"]: item for item in case["coverage_preflight"]["support"]}
        self.query = case["coverage_preflight"]["retrieval"]["query"]
        self.chat.knowledge = self.knowledge
        self.chat.model.turn.side_effect = model
        return self.ask(case["frozen_case"]["conversation"][0]["content"])["result"]

    def read_local(self, receipt):
        self.assertEqual(receipt["status"], "ok")
        self.assertTrue(receipt["evidence_id"])
        hits = {hit["chunk_id"]: hit for hit in receipt["data"]["hits"]}
        self.assertEqual(hits.keys(), self.support.keys())
        for identifier, hit in hits.items():
            frozen = self.support[identifier]
            original = self.knowledge.materials[hit["doc_id"]]
            self.assertEqual(original["sha256"], frozen["source_sha256"])
            self.assertEqual(hit["source_url"], frozen["source_url"])
            self.assertIn(frozen["excerpt"], original["parts"][identifier])
        self.local = receipt

    @staticmethod
    def readback(messages):
        return {row["tool_call_id"]: json.loads(row["content"]) for row in messages if row["role"] == "tool"}

    def test_t08_sufficient_team_corpus_uses_model_synthesis_without_web(self):
        answer = "可从甲秀楼步行到护国路找小吃。点粉面时先问能否不放辣椒，辣油单放；南门口有游客这样点过，仍以店家当天做法为准。"

        def model(messages, **options):
            read = self.readback(messages)
            if not read:
                return self.call(KB_NAME, "local", self.query, options)
            self.read_local(read["local"])
            if options.get("tools"):
                return self.call("finish_answer", "finish", {}, options)
            links = [self.support[key]["source_url"] for key in sorted(self.support)]
            return self.final(answer + "\n" + "\n".join(f"[本地游客资料]({link})" for link in links),
                              [self.local["evidence_id"]])

        result = self.start_case("T08", model)
        self.assertEqual(result["state"], "completed")
        self.assertTrue(result["assistant_text"].startswith(answer))
        self.assertEqual(result["trace"]["reply_composer"]["source"], "agent")
        self.assertEqual([row["name"] for row in result["trace"]["tools"]], [KB_NAME])
        self.assertEqual(self.chat.model.turn.await_count, 3)
        self.assertFalse(self.chat.model.turn.await_args.kwargs.get("tools"))
        self.assertEqual(result["evidence_ids"], [self.local["evidence_id"]])
        self.assertEqual({source["url"] for source in result["sources"]},
                         {item["source_url"] for item in self.support.values()})
        self.chat.registry.call.assert_not_awaited()
        self.reader.assert_not_awaited()

    def run_bridge_case(self, *, with_original=False, unverified=None):
        self.search_result = ({"results": [{"url": self.LINK, "title": "受控花溪线索", "excerpt": self.LEAD}]}
                              if with_original or unverified else self.cases["T09"]["frozen_case"]["fixtures"]["general_search"])
        preserved = "本地报道提到两地有桥连通，咖啡店靠近花溪河。桥名待核实。"

        def model(messages, **options):
            read = self.readback(messages)
            if not read:
                offered = {spec["function"]["name"] for spec in options.get("tools") or ()}
                self.assertFalse({web.SEARCH, web.FETCH} & offered)
                return self.call(KB_NAME, "local", self.query, options)
            self.read_local(read["local"])
            if "discover-web" not in read:
                capabilities = ["web.search"] + ["web.fetch"] * with_original
                return self.call(DISCOVER, "discover-web", {"capability_ids": capabilities}, options)
            self.assertEqual(read["discover-web"]["status"], "ok")
            if "search" not in read:
                return self.call(web.SEARCH, "search", {"search_queries": ["花溪公园 十字街 过河 桥名"],
                    "leg": {"mode": "partial", "local_observation_ids": [self.local["observation_id"]],
                            "missing": "连接花溪公园和十字街的桥名"}}, options)
            self.assertIsNone(read["search"].get("evidence_id"))
            refs = [self.local["evidence_id"]]
            answer = preserved
            if with_original:
                if "fetch" not in read:
                    return self.call(web.FETCH, "fetch", {"urls": [self.LINK], "objective": "核对原文是否写出桥名"}, options)
                original, = read["fetch"]["data"]["results"]
                self.assertEqual(original["source_kind"], "web_original")
                self.assertEqual(original["excerpts"], [self.ORIGINAL])
                refs.append(read["fetch"]["evidence_id"])
                answer += f" 受控网页原文还提到沿河路面湿滑，步行留意脚下。\n[受控网页原文]({self.LINK})"
            if options.get("tools"):
                return self.call("finish_answer", "finish", {}, options)
            if unverified and not any(unverified[1] in (row["content"] or "") for row in messages):
                return self.final("本地报道提到两地有桥连通。" + unverified[0], refs)
            link, = [item["source_url"] for item in self.support.values()]
            return self.final(answer + f" [本地报道]({link})", refs, unknown=True)

        result = self.start_case("T09", model)
        self.assertEqual(result["state"], "partial")
        self.assertNotIn("云鹤桥", result["assistant_text"])
        tools = result["trace"]["tools"]
        requests = result["trace"]["model"]
        self.assertTrue(result["assistant_text"].startswith(preserved),
                        (result["assistant_text"], [(row.get("name"), row.get("error")) for row in tools],
                         result["trace"].get("stop_reason"), result["trace"].get("answer_guard")))
        self.assertEqual([row["name"] for row in tools], [KB_NAME, DISCOVER, web.SEARCH] + [web.FETCH] * with_original)
        self.assertEqual(len(requests), 6 if with_original or unverified else 5)
        final_requests = requests[-2:] if unverified else requests[-1:]
        self.assertTrue(all(not row["tool_schema_hashes"] for row in final_requests))
        search = tools[2]["leg"]
        self.assertEqual(search["mode"], "partial")
        self.assertEqual(search["decision"], "allowed")
        self.assertEqual(search["local_observation_ids"], [self.local["observation_id"]])
        self.assertEqual(search["readback_ids"], ["local", "discover-web"])
        self.chat.registry.call.assert_awaited_once()
        refs = [self.local["evidence_id"]]
        if with_original:
            self.reader.assert_awaited_once_with(self.LINK)
            self.assertEqual(tools[3]["url_sources"][0]["source_tool_call_id"], "search")
            self.assertIn("沿河路面湿滑", result["assistant_text"])
            refs.append(tools[3]["observation_evidence_id"])
        else:
            self.reader.assert_not_awaited()
        self.assertEqual(result["evidence_ids"], refs)
        return result

    def test_t09_frozen_empty_search_keeps_local_fact_and_unverified_bridge(self):
        self.run_bridge_case()

    def test_t09_reads_injected_original_and_cites_separate_evidence(self):
        result = self.run_bridge_case(with_original=True)
        self.assertEqual({row["scope"] for row in result["sources"]}, {"local_kb", "web"})
        self.assertEqual(result["trace"]["reply_composer"]["source"], "agent")

    def test_t09_rejects_unread_lead_as_bridge_fact_and_keeps_local_answer(self):
        for text, reason in ((self.LEAD, "unverified_search_excerpt"),
                             ("有资料说桥名就是云鹤桥。", "unverified_search_original")):
            with self.subTest(reason=reason):
                self.chat.registry.call.reset_mock()
                result = self.run_bridge_case(unverified=(text, reason))
                self.assertEqual(result["trace"]["answer_delivery"]["repair_reason"], reason)
                self.assertEqual(result["trace"]["reply_composer"]["source"], "agent_repaired")
                self.new_conversation()
