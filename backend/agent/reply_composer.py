"""One per-run owner for model prose, verified fallback facts and Reply v2 delivery."""
import asyncio
import json
import re
import time

from .context import advisor_focus, context, text_only_intent
from .context_manager import ContextManager, estimated_tokens
from .memory_patch import ORDINARY_MEMORY_FIELDS
from .dates import question_dates
from .run_completion import HARD_STOPS


def unique_paragraphs(text):
    # Treat complete lines as units. The same amount on two different offers is not a duplicate.
    seen = set()
    kept = []
    for line in text.split("\n"):
        key = line.strip()
        if key and key in seen:
            continue
        kept.append(line)
        seen.add(key)
    return "\n".join(kept)


class ReplyComposer:
    def __init__(self, question, history, state, *, history_page=None):
        self.question = question
        self.history = tuple(history)
        self.context_manager = ContextManager(self.history, history_page)
        self.core_tokens = 0
        self.state = state or {}
        self.memory_session = None
        self.scope_changed = False
        self.draft = None
        self.draft_source = "agent"
        self.confirmed = {k: v["value"] for k, v in self.state.get("slots", {}).items()}
        self.constraints = (
            "只引用本轮观察和已提供的有效历史证据，保留适用的日期、地点、人数、计价单位与未知项。",
            "不能声称已经预订、付款或改变正式行程。",
        )

    def set_manual_context(self, groups):
        if groups:
            self.state = {**self.state, "manual_query_groups": groups}
        else:
            self.state = {key: value for key, value in self.state.items() if key != "manual_query_groups"}

    def reset_scope(self, state, history):
        self.scope_changed = True
        self.state = state
        self.history = tuple(history)
        self.core_tokens = 0
        self.context_manager = ContextManager(
            self.history, self.history_store.page if self.history_store is not None else None)
        self.confirmed = {key: entry["value"] for key, entry in state.get("slots", {}).items()}
        self.draft = None
        self.draft_source = "agent"

    def refresh_memory(self, state, invalidates):
        """Retain model-visible projections still applicable to the new run state."""
        previous = self.state
        invalidated = set()
        projected = ("selected_query_result", "related_query_results", "confirmed_transport_queries",
                     "confirmed_place_choice", "candidate_selection_hint")
        self.state = {key: value for key, value in state.items() if key not in projected}
        for name in projected[:3]:
            records = previous.get(name)
            if not records:
                continue
            records = [records] if name == "selected_query_result" else records
            kept = []
            for row in records:
                if invalidates(row):
                    invalidated.update(row.get("evidence_ids", ()))
                else:
                    kept.append(row)
            if kept:
                self.state[name] = kept[0] if name == "selected_query_result" else kept
        if place_choice := previous.get("confirmed_place_choice"):
            receipts = []
            for row in place_choice.get("receipts", ()):
                if invalidates({"name": row.get("tool"), "observed": row.get("data"), **row}):
                    invalidated.add(row["evidence_id"])
                else:
                    receipts.append(row)
            self.state["confirmed_place_choice"] = {**place_choice, "receipts": receipts}
        if not invalidated and (hint := previous.get("candidate_selection_hint")):
            self.state["candidate_selection_hint"] = hint
        retained = []
        for row in previous.get("retained_task_receipts", ()):
            if invalidates(row):
                invalidated.add(row["evidence_id"])
            else:
                retained.append(row)
        if retained:
            self.state["retained_task_receipts"] = retained
        self.confirmed = {key: entry["value"] for key, entry in state.get("slots", {}).items()}
        return invalidated

    def messages(self, effective_question, preferences, bound, *, include_history=True):
        hidden_fields = {"task_state", "url_provenance", "trip_start_message", "review_options",
                         "quote_context_versions", "structured_results", "history_segments", "trip_archive",
                         "prior_trip", "scope_note", "trip_scope_provenance"}
        if self.state.get("candidate_selection_hint"):
            hidden_fields.update({"candidate_context_refs", "selected_candidate",
                                  "selected_query_ref", "selected_query_candidate"})
        memory = {k: v for k, v in self.state.items() if k not in hidden_fields}
        session = self.memory_session
        if session is not None:
            memory["slots"] = {
                key: {**entry, "provenance": (
                    "confirmed_form" if entry.get("confirmed_input") else
                    "user_quote" if entry.get("quote") else "legacy_cached")}
                for key, entry in memory.get("slots", {}).items()
            }
        messages, prompt_hash, skills = context(
            self.question, (), memory, preferences, include_history=False)
        self.core_tokens = estimated_tokens([memory, preferences]) if memory or preferences else 0
        if session is not None:
            scope = {"base_version": session.state["version"], "source_message_id": session.source_message_id,
                     "fields": sorted(ORDINARY_MEMORY_FIELDS), "trip_options": session.trip_options,
                     "active_trip_context_id": session.state.get("trip_context_id", 1)}
            messages[0]["content"] += (
                "\n当前消息可提出本会话普通条件更新。下列范围由服务端绑定："
                + json.dumps(scope, ensure_ascii=False, separators=(",", ":"))
                + "。仅引用本轮游客原话的连续片段；明确更正优先于旧缓存。没有新事实时省略更新。"
                  "旧缓存是历史提取结果，已确认表单、真实锁定事项与普通条件分开。"
                  "用户转述的确认单仅是用户所述，不表示本系统确认了业务操作。"
                  "假设、备选与助手建议不覆盖已确定条件。"
                  "游客明确要开新一趟，或切回以上可识别的旧旅行时，先用工具按本轮原话提交旅行范围动作；"
                  "切回只用 trip_options 发给你的引用。歧义未解决时问一句，不猜目标。"
                  "只需要讨论或展示草案时直接给方案，不要求补填日期、目录 ID 或生成正式卡片；"
                  "按用户曾给定的顺序展示明确指定的修改；有正式确认动作时才走原业务确认。"
            )
            self.core_tokens += estimated_tokens(scope)
        if effective_question != self.question:
            dates = sorted(question_dates(effective_question))
            if dates:
                messages[0]["content"] += "\n本轮请求的日期参考：" + "、".join(dates)
        if memory.get("confirmed_map_points"):
            messages[0]["content"] += ("\nconfirmed_map_points 是游客在本会话地图上亲自确认的地点。origin 是起点，"
                                       "destination 是终点或下车点。询问选点时按已保存名称和完整地址回答，"
                                       "没有选定的一端说明尚未选定。")
        if memory.get("confirmed_place_choice"):
            messages[0]["content"] += (
                "\nconfirmed_place_choice 是游客刚点选的地点，其中 request 是这组候选对应的原委托。"
                "用 selected 确认地点，按原委托和 goals 判断是否还有应在选点后续办的事项。"
                "已有 receipts 直接使用，引用其中的 evidence_id，不重复查询。"
                "原委托只要选点时给出选点结果。原委托要求选点后继续时，本轮直接决定和执行剩余事项。"
                "如果选择补齐了目标的缺项，只重新登记该目标以清除缺项，并保留原有依赖。"
                "仍缺其他必要条件时才追问。")
        if memory.get("previous_traveler_notes"):
            messages[0]["content"] += (
                "\nprevious_traveler_notes 是上一轮已向游客引用的游记原帖及摘录。"
                "游客要求沿用刚才的游记，或只调整刚才建议的时长时，直接使用原摘录和证据 ID。"
                "保留原帖链接，不重新检索或换篇。摘录未支持的部分按一般建议表述，不能说是游记原文。")
        if memory.get("candidate_selection_hint"):
            messages[0]["content"] += ("\ncandidate_selection_hint 表示没有可用的唯一候选。"
                                       "只有当前请求仍依赖该候选时才请用户选择或重查，不能引用未选或过期结果。"
                                       "用户已改问其他事项时，按新请求处理。")
        if memory.get("confirmed_transport_queries"):
            messages[0]["content"] += ("\nconfirmed_transport_queries 是游客已确认条件后实际查到的铁路与航班候选。"
                                       "游客要求比较已有结果时，用相应查询的 evidence_ids，直接按这些记录回答。"
                                       "按日期、方向、上下车站或机场、人数和席别核对可比性；给出具体班次、时刻和票价口径。"
                                       "区分单人票价与全组、车上或机上时间与门到门时间。参考价和余票只代表查询时。"
                                       "缺结果时结合历史中的实际查询反馈说明缺哪一项，不能推断没有班次、已售罄或价格为零。")
        if memory.get("retained_task_receipts"):
            messages[0]["content"] += (
                "\nretained_task_receipts 是当前旅行已完成目标的原有回执。"
                "仅在对象、日期与条件适用时使用，标明来自已有查询；不为完成同一个目标重新调用工具。")
        if memory.get("manual_query_groups"):
            messages[0]["content"] += (
                "\nmanual_query_groups 是用户手动操作实际获得、仍有权限查看的历史查询。"
                "各组的 selected_candidate_id 表示游客显式选中的候选，可以同时有车次、航班和酒店。选中不代表预订。"
                "displayed_order 是各组页面上的原展示顺序，可用于理解‘第二家’等指代；"
                "结合本次话语和当前范围定位具体组和候选。组间确有歧义才追问。"
                "说明取舍或回顾时沿用该组实际结果；证据仅放在 evidence_ids，"
                "不要把上次价格或库存当作实时信息，也不要把讨论写成选定、重查或预订。"
            )
            if any(group["task_type"] == "hotel_search" for group in memory["manual_query_groups"]):
                messages[0]["content"] += (
                    "用户只补充影响住宿的条件时，直接进入作答，在终稿同时提交有原话来源的会话条件更新。"
                    "按新条件回应，人数、日期或地点变了就说明需重核的实际原因，省略不适用旧报价的数值和证据 ID。"
                )
        if session is not None and any(offer.get("observation_id") for offer in memory.get("candidate_context_refs", ())):
            messages[0]["content"] += (
                "\ncandidate_context_refs 中有 observation_id 的条目是上次实际展示的报价或班次。"
                "只引用记录支持的条件和观察编号，价格和时刻只代表原查询。讨论这些记录不等于确认候选。")
        if memory.get("selected_query_result"):
            messages[0]["content"] += ("\nselected_query_result 是本会话中有效的历史候选，related_query_results 是可供比较的旧结果。"
                                       "只在与本轮请求有关时使用。仅解释或比较历史结果时直接引用原 evidence_ids，不重新查询。"
                                       "用户要求新事实时可调用适用的已授权只读工具。地点、日期以用户本轮明确表述为准。"
                                       "本轮没有要求继续上次任务时，不额外查询。接驳时间、酒店入住截止时间等缺项保持未知。"
                                       "旧结果不能作为当前库存或价格的保证；需要新航班、铁路或酒店查询时准备确认表单。"
                                       "使用旧证据时在正文说明是上次查询，原证据 ID 仅放在 evidence_ids 数组，不用资料占位符。")
        goals = (self.state.get("task_state") or {}).get("goals", [])
        statuses = {cap: goal["status"] for goal in goals for cap in goal.get("capability_ids", [])}
        if statuses and (session is not None or text_only_intent(self.question) == "advice"):
            messages[0]["content"] += "\n上一轮查询的完成状态：" + json.dumps(statuses, ensure_ascii=False)
            messages[0]["content"] += "。失败或缺项仅按条件讨论；查询日不是行程第一天，已知时间以游客或已核实的查询为准。"
        if session is not None or text_only_intent(self.question) in {"advice", "trip_statement"}:
            messages[0]["content"] += "\n游客偏好只用于取舍。助手历史中提过的具体方案、时刻和比例都是建议，除非游客明确采用；正式安排以绑定行程为准。"
        if bound:
            self.confirmed.update(bound)
        messages[0]["content"] += "\n" + "".join(self.constraints)
        if include_history:
            messages, _, _ = self.context_manager.pack(messages, [], 1600, core_tokens=self.core_tokens)
        return messages, prompt_hash, skills

    def historical_evidence(self):
        selected = self.state.get("selected_query_result") or {}
        related = self.state.get("related_query_results", ())
        transport = self.state.get("confirmed_transport_queries", ())
        place_choice = self.state.get("confirmed_place_choice") or {}
        notes = self.state.get("previous_traveler_notes", ())
        manual_groups = self.state.get("manual_query_groups", ())
        retained = self.state.get("retained_task_receipts", ())
        offers = (self.state.get("candidate_context_refs", ())
                  if self.memory_session is not None and not self.state.get("candidate_selection_hint") else ())
        return ({ref for result in (selected, *related, *transport, *manual_groups) for ref in result.get("evidence_ids", ())}
                | {row["evidence_id"] for row in (*place_choice.get("receipts", ()), *notes, *retained)}
                | {row["observation_id"] for row in offers if row.get("observation_id")})

    def conversational_draft(self, final, intent):
        """Remove a stock acknowledgement only when a substantive clause follows."""
        text = final["text"]
        if intent in {"trip_statement", "advice"}:
            lead = re.match(r"^(?:(?:好的|明白了?|收到)[，。！、：:\s]+)?(?:我?(?:记下了|知道了|已经了解你的需求)[，。！：:\s]+)?", text)
            remaining = text[lead.end():].strip()
            if remaining:
                text = remaining
        if intent == "trip_statement" and final.get("kind") == "clarification":
            # A volunteered condition needs no planning questionnaire. Keep the useful
            # statement if only the last sentence requests an unneeded itinerary detail.
            question = re.search(r"[^。！？?\n]*(?:出发日期|什么时候走|哪天出发|哪天开始|哪一天到|具体日期|想去哪里)[^。！？?\n]*[？?]$", text)
            if question and text[:question.start()].strip() and not self.state.get("pending_question"):
                text = text[:question.start()].rstrip()
                final = {**final, "kind": "answer"}
        if intent in {"advice", "trip_statement"} and self.confirmed.get("早起"):
            # A qualitative preference does not specify a new daily departure time.
            clock = r"(?:早上|上午|每天)?\s*[零一二两三四五六七八九十0-9]{1,3}\s*(?:点(?:半|钟)?|[:：][0-5][0-9])"
            user_text = " ".join([self.question, *(m["content"] for m in self.history if m.get("role") == "user")])
            if not re.search(clock, user_text) and not self.state.get("trip_ref"):
                # A statement containing only this preference supplies no clock time.
                if (intent == "trip_statement" and re.search(clock, text)
                        and re.fullmatch(r"(?:我|我们)?(?:(?:这次|这趟)(?:旅行|出行)?)?(?:不想|不愿|不喜欢)早起[。！!]*", self.question.strip())):
                    text = "记下了，你不想早起。比较车次或航班时，我会把出发时刻和前往车站或机场的时间一起考虑。"
                text = re.sub(r"(?:每天)?" + clock + r"(?:以|之)?后(?:再|才)?(?:出门|出发)", "晚些出发", text)
                text = re.sub(r"从" + clock + r"(?:以|之)?后开始", "晚些开始", text)
                text = re.sub(r"(?:出发时间|首站时间)(?:都)?(?:放在|定在|安排在)" + clock + r"(?:以|之)?后", "出发时间留宽松些", text)
                text = re.sub(r"第一站不早于" + clock + r"(?:左右)?", "第一站留宽松一些", text)
            text = re.sub(r"^这条不再重复讨论[—，。]+", "", text)
        if intent == "advice":
            must = str(self.confirmed.get("must_visit", ""))
            def conditional(match):
                place = match["place"]
                return match[0] if place in must or place.startswith(("如果", "假设", "若", "要是")) else f"{match['boundary']}如果你们把{place}作为重点，"
            text = re.sub(r"(?P<boundary>^|[。！？\n])(?:既然|因为)?(?P<place>[\u4e00-\u9fff]{2,8}?)"
                          r"是(?:你们?|这趟|本次|行程|旅行|的)*(?:核心|必去(?:项|景点)?|重点)[，,]", conditional, text)
            def uncertain_priority(match):
                place = match[1]
                return match[0] if place in must else f"你想花多少时间游览{place}"
            text = re.sub(r"你(?:们)?的必去名单里([\u4e00-\u9fff]{2,10}?)占多大比重", uncertain_priority, text)
            if advisor_focus(self.question) == "pace":
                text = re.sub(r"每(?:换|转到)一个城市(?:基本|往往|通常)?(?:要|都要)(?:牺牲|花|耗费)"
                              r"(?:大半天|半天|一天|[一二两三四五六0-9]+小时)", "多次跨城会挤占游览时间", text)
            travel_goals = [g for g in (self.state.get("task_state") or {}).get("goals", [])
                            if {"rail.tickets", "flight.search"}.intersection(g.get("capability_ids", []))]
            if travel_goals and not any(g.get("evidence_ids") for g in travel_goals) and re.search(r"飞机|高铁|航班", text):
                sentences = re.findall(r"[^。！？\n]+[。！？]?|\n", text)
                kept = [part for part in sentences if not re.search(
                    r"(?:半天|大半天|接近一天|[零一两二三四五六七八九十0-9]+(?:个)?(?:小时|分钟)|"
                    r"(?:是|作为)行程第一天|(?:票价|票面|车票|机票)[^。！？]{0,8}[0-9]+元)", part)]
                text = "".join(kept).strip() or "具体班次和接驳还没核实。若更怕搬行李，可以先比较哪种方式换乘更少。"
        if intent == "advice" and advisor_focus(self.question) == "flight_options":
            # These scoped snapshots verify the departure clock, not fares or baggage rules.
            offers = {o["label"]: o for o in self.state.get("candidate_context_refs", [])
                      if o.get("category") == "flight"}
            checked = []
            for sentence in re.findall(r"[^。！？\n]+[。！？]?", text):
                labels = set(re.findall(r"(?<![A-Za-z0-9])[A-Z0-9]{2}\d{3,4}(?![A-Za-z0-9])", sentence))
                if labels - offers.keys():
                    continue
                clocks = re.findall(r"\d{1,2}[:：]\d{2}", sentence)
                if clocks and (len(labels) != 1 or any(t not in offers[next(iter(labels))]["display"] for t in clocks)
                               or re.search("到达|抵达|落地", sentence)):
                    continue
                if re.search(r"[元块]|折扣|便宜|最低价|含税|免费|保证|余票|有票|已含|更贵|(?<!未)包含|\d+\s*(?:分钟|小时|公斤)", sentence):
                    continue
                checked.append(sentence)
            if "".join(checked) != text:
                final = {**final, "_prose_repaired": True}
            text = "".join(checked)
            if offers and not any(label in text for label in offers):
                final = {**final, "_candidate_fallback": True}
                ordered = sorted(offers.values(), key=lambda offer: offer["value"])
                pick = ordered[-1] if self.confirmed.get("早起") else None
                if pick and sum(o["value"] == pick["value"] for o in ordered) == 1:
                    text = f"按你们不想早起的偏好，我会先看{pick['label']}。上次查到它{pick['display']}，是这几班里出发最晚的。"
                else:
                    text = "上次查到的出发时间分别是" + "、".join(f"{o['label']}（{o['display']}）" for o in ordered) + "。你们更想晚些出发，还是早些到？"
        if intent == "advice" and advisor_focus(self.question) == "budget":
            # This opinion path has no current supplier quotes. Reject an invented
            # itemized estimate without discarding the model's qualitative tradeoffs.
            amount = r"(?:[0-9]+(?:[.][0-9]+)?|[一二两三四五六七八九十]+[百千万][零一二两三四五六七八九十]*)"
            priced = re.compile(amount + r"(?:\s*[-–—~至到]\s*" + amount + r"|\s*(?:元|块|%|％))")
            chunks = re.findall(r"[^。！？\n]+[。！？]?|\n", text)
            budget = self.confirmed.get("budget_yuan")
            keep = []
            for part in chunks:
                # Match line items against the draft, preserving the stated budget itself.
                claims = re.sub(rf"(?:总?预算|预算上限)(?:是|为|只有|约)?\s*{budget}\s*元", "", part) if budget else part
                if priced.search(claims) or re.search(r"(?:占|吃掉)大半预算|(?:住宿|交通|餐饮|门票|合计)[：:]\s*[0-9]", claims):
                    continue
                keep.append(part)
            if len(keep) < len(chunks):
                text = re.sub(r"\n{2,}", "\n", "".join(keep)).strip()
                if not text or text.endswith(("：", ":")):
                    text = "先留出往返交通和住宿的钱，再用余额选最想去的景点。房价和车票核实后才能算出能花多少。"
        if (self.confirmed.get("budget_yuan") and not self.confirmed.get("budget_scope")
                and (advisor_focus(self.question) == "budget" or intent == "trip_statement" and "预算" in self.question)
                and re.search(r"(?:折合|算下来|平均|即|，)人均(?:每天)?(?:约)?[零一二两三四五六七八九十0-9]", text)
                and not re.search(r"(?:如果|若|假设|按).{0,15}(?:总预算|合计|全团|两人共)", text)):
            text = "按全程所有人合计的口径估算，" + text
        return {**final, "text": text}

    def expand_facts(self, final, rows, *, composite=False, card_refs=()):
        """Resolve optional numbered references against this decoded answer's own evidence list."""
        text = final["text"]
        if "【资料" not in text:
            return
        from .knowledge import NAME as knowledge_tool
        from .protocol import FINAL_TEXT_LIMIT
        from .runtime import partial_from_observations
        facts = {r["observation_evidence_id"]: r for r in rows
                 if r.get("status") == "PASS" and r.get("observation_evidence_id")
                 and not r.get("memory_scope_stale")}
        used = set()

        def expand(match):
            index = int(match[1]) - 1
            refs = final["evidence_ids"]
            if not 0 <= index < len(refs) or refs[index] in used:
                raise ValueError("unknown_evidence")
            ref = refs[index]
            if ref in card_refs:
                used.add(ref)
                return ""
            if ref not in facts:
                raise ValueError("unknown_evidence")
            row = facts[ref]
            if row["name"] in {knowledge_tool, "dining_search"}:
                # These receipts support the model's summary without expanding the whole list.
                used.add(refs[index])
                return ""
            if row["name"] not in {"resolve_guizhou_place", "weather_forecast", "route", "hotel_search",
                                   "get-tickets", "search_flights", "taxi_quote", "family_fare", "cost_summary"}:
                raise ValueError("invalid_final_text")
            if row["name"] in {"weather_forecast", "route"}:
                prefix = text[:match.start()].rsplit("\n", 1)[-1].rstrip()
                suffix = text[match.end():].lstrip(" \t")
                if ((prefix and not prefix.endswith(("。", "！", "？", "：", ":", "!", "?")))
                        or suffix.startswith(tuple("、，。！？；：,.!?;:"))):
                    raise ValueError("invalid_final_text")
            body = partial_from_observations([row], ending="").strip()
            if not body:
                raise ValueError("invalid_final_text")
            used.add(refs[index])
            return body

        expanded = re.sub(r"【资料([1-9][0-9]?)】", expand, text).strip()
        if not expanded or "【资料" in expanded or len(expanded) > FINAL_TEXT_LIMIT:
            raise ValueError("invalid_final_text")
        final["text"] = expanded

    def offer(self, final, *, repaired=False):
        self.draft_source = "agent_repaired" if repaired or final.get("_prose_repaired") else "agent"
        if final.get("_candidate_fallback"):
            self.draft_source = "verified_fallback"
        # A copy matters: legacy verification paths can replace final.text in place.
        self.draft = (final["text"], final["kind"], frozenset(final["evidence_ids"]))

    async def quote_draft(self, model, packet, effort, budget, emit):
        """A final-only model turn with the already selected, read-only quote."""
        from backend.dispatch_budget import model_dispatch_scope
        from backend.retry_policy import retry_chain
        from .protocol import decode_final, final_repair_instruction
        from .taxi_delivery import taxi_text

        if model is None:
            return
        allowance = (model.effective_max_tokens(650, reasoning_effort=effort)
                     if hasattr(model, "effective_max_tokens") else 650)
        messages, _, _ = self.messages(self.question, None, {}, include_history=False)
        ref, = packet["evidence_ids"]
        quote = packet["result"]
        messages[0]["content"] += (
            "\n用户已确认点位，请结合上一轮需求直接解释报价。写清起终点、车型及每种车型的整车预估区间；"
            "报价要对应已选起终点和车型，按元表达整车预估。比较时区分报价下限和上限。"
            "按游客所需解释如何选择。规划缓冲标明是建议，别将它写成供应商规定或真实行车耗时。")
        data = {k: quote.get(k) for k in ("from_label", "to_label", "departure_at", "vehicle_class", "quote_scope",
                                           "booking_status", "price_status", "checked_at", "source", "source_url")}
        data["options"] = [{"vehicle_class": row["vehicle_class"], "min_yuan": row["min_fen"] / 100,
                            "max_yuan": row["max_fen"] / 100} for row in quote["options"]]
        messages.append({"role": "user", "content": json.dumps({
            "data": data,
            "reply_format": {"kind": "answer", "text": "根据以上报价，用中文答复游客",
                             "uncertainties": [], "evidence_ids": [ref]},
        }, ensure_ascii=False)})
        trace = packet["trace"]
        delivery = trace.setdefault("answer_delivery", {"repair_count": 0})
        for attempt in (1, 2):
            # The verified quote remains usable if optional model wording cannot be obtained.
            timeout = budget.remaining() - 1
            if timeout <= 0 or not budget.can_model(allowance, final=True):
                return
            packed, history_info, fits = self.context_manager.pack(messages, [], allowance, core_tokens=self.core_tokens)
            if not fits:
                trace["quote_draft_skip_reason"] = "context_limit"
                return
            record = {"step": attempt, "purpose": "selected_quote", "context_window": history_info,
                      "readback_ids": [trace["tools"][-1]["id"]], "reasoning_effort": effort,
                      "provider": getattr(model, "provider", None), "model_id": getattr(model, "model_id", None)}
            if attempt == 2:
                delivery["repair_count"] = 1
            await emit("model.started", record.copy())
            trace["model"].append(record)
            started = time.monotonic()
            payload = None
            try:
                with retry_chain(), model_dispatch_scope(final=True, retry=attempt > 1):
                    status, payload = await asyncio.wait_for(
                        model.turn(packed, max_tokens=650, reasoning_effort=effort,
                                   response_format={"type": "json_object"}), timeout=timeout)
                record["http_status"] = status
                if status != 200:
                    return
            except (TimeoutError, RuntimeError, KeyError, IndexError, TypeError, ValueError):
                record["error"] = "quote_draft_unavailable"
                return
            finally:
                record["elapsed_ms"] = round((time.monotonic() - started) * 1000)
                if isinstance(payload, dict):
                    record["usage"] = payload.get("usage")
                    choices = payload.get("choices") or []
                    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
                        record["finish_reason"] = choices[0].get("finish_reason")
                await emit("model.responded", record.copy())

            conflicts = []
            try:
                choice = payload["choices"][0]
                message = choice["message"]
                if record.get("finish_reason") != "stop" or not isinstance(message, dict) or message.get("tool_calls"):
                    raise ValueError("invalid_quote_final")
                final = decode_final(message.get("content"), {ref})
                delivery["model_final_text"] = final["text"]
                if final["kind"] != "answer" or final["evidence_ids"] != [ref] or re.search("[？?]", final["text"]):
                    raise ValueError("invalid_quote_final")
                self.expand_facts(final, trace["tools"])
                accepted = taxi_text(final["text"], quote, conflicts=conflicts)
            except (KeyError, IndexError, TypeError, ValueError, AttributeError):
                accepted = None
                conflicts = [{"code": "invalid_quote_final", "field": "response"}]
            if accepted is not None:
                delivery["accepted_final_text"] = accepted
                packet["assistant_text"] = accepted
                packet["_composed_source"] = "agent_repaired" if attempt == 2 or accepted != final["text"] else "agent"
                return
            if not conflicts:
                conflicts = [{"code": "unverified_taxi_quote", "field": "quote_scope"}]
            for issue in conflicts:
                issue["evidence_id"] = ref
            delivery.setdefault("conflicts", []).extend(conflicts)
            delivery["rewrite_reason"] = conflicts[0]["code"]
            if attempt == 1:
                delivery["repair_reason"] = conflicts[0]["code"]
                if previous_text := delivery.get("model_final_text"):
                    messages.append({"role": "assistant", "content": previous_text})
                messages.append({"role": "user", "content": final_repair_instruction({ref})
                                 + "\n报价终稿校验反馈：" + json.dumps(conflicts, ensure_ascii=False)
                                 + "。只修正列出的问题，保留可核实的报价与其他适用建议，使用前面同一份报价。"})
            else:
                return

    def compose(self, packet, task_state):
        trace = packet.setdefault("trace", {})
        state = packet.get("state", "failed")
        kind = packet["result"]["kind"]
        text = packet["assistant_text"]
        strategy = self.strategy(state, kind, trace.get("tools", ()))
        source = "verified_fallback" if trace.get("answer_guard") or kind == "taxi_quote" else "workflow"
        checked_source = packet.pop("_composed_source", None)
        if checked_source:
            source = checked_source
        elif self.draft:
            draft, _, _ = self.draft
            if text == draft or text.startswith(draft + "\n\n"):
                source = self.draft_source
            else:
                source = "verified_fallback"
        packet["assistant_text"] = text if strategy == "planning" else unique_paragraphs(text)
        if kind == "clarification":
            packet["result"]["question"] = packet["assistant_text"]
        for field in ("uncertainties", "evidence_ids"):
            packet[field] = list(dict.fromkeys(packet.get(field, ())))
        trace["reply_composer"] = {"strategy": strategy, "source": source}
        return packet

    def strategy(self, state, kind, tools):
        if state == "needs_input":
            return "clarification"
        if kind in {"itinerary", "patch_preview", "patch_receipt", "recheck", "trip_exports"}:
            return "planning"
        if state in {"partial", "failed"}:
            return "partial"
        if re.search(r"对比|比较|取舍|哪个好|怎么选|哪个更", self.question):
            return "comparison"
        intent = text_only_intent(self.question)
        if intent in {"chat", "trip_statement"}:
            return "chat"
        return "query" if any(row.get("status") in {"PASS", "FAIL"} for row in tools) else "simple"

    def query_delivery(self, result, task_state, *, question, query, map_parameters, bound, quotes,
                       provider_log, discoveries):
        """Package verified query facts and typed controls. compose() selects the final prose."""
        from .chat_choices import displayed_choices
        from .knowledge import NAME as KB_NAME, PLACE_NAME
        from .notice_verification import NAME as NOTICE_NAME
        from .protocol import reply
        from .runtime import delivery_gap, partial_from_observations
        from .transport import RAIL_TICKETS, rail_only_intent

        run_id = result["run_id"]
        result = task_state.link_choice(displayed_choices(run_id, result))
        trace = result.get("trace", {})
        tools = trace.get("tools", [])
        cited_read = (result.get("_composed_source") in {"agent", "agent_repaired"}
                      and trace.get("answer_delivery", {}).get("accepted_final_text")
                      and any(row.get("name") in {KB_NAME, "web_fetch"} and row.get("status") == "PASS"
                              and not row.get("memory_scope_stale")
                              and row.get("observation_evidence_id") in result.get("evidence_ids", ())
                              for row in tools))
        if trace.get("stop_reason") not in HARD_STOPS:
            from .compound_delivery import transport_packet
            packet = transport_packet(self, result, task_state)
            if packet is not None:
                return packet
        if (task_state.composite and self.draft and trace.get("answer_guard") in {None, "unverified_stay_total"}
                and trace.get("stop_reason") not in HARD_STOPS):
            from .compound_delivery import compound_draft
            packet = compound_draft(self, result, task_state)
            if packet is not None:
                return packet
        if result.get("result", {}).get("kind") == "candidate_choices":
            if task_state.composite:
                others = [row for row in tools if row.get("name") not in {"taxi_points", PLACE_NAME}]
                summary = partial_from_observations(others, ending="").strip()
                if summary:
                    result["assistant_text"] = summary + "\n" + result["assistant_text"]
                result["evidence_ids"].extend(row["observation_evidence_id"] for row in others
                                              if row.get("observation_evidence_id"))
            return result
        if task_state.composite and (missing := task_state.clarification()):
            field, inquiry = missing
            text = ("\n".join(dict.fromkeys((result["assistant_text"], inquiry))) if cited_read else
                    partial_from_observations(tools, ending=inquiry))
            evidence = (result["evidence_ids"] if cited_read else
                        [row["observation_evidence_id"] for row in tools if row.get("observation_evidence_id")])
            packet = reply(run_id, "needs_input", text, "clarification", trace, result["uncertainties"], evidence)
            packet["result"]["field"] = field
            packet["_composed_source"] = result["_composed_source"] if cited_read else "verified_fallback"
            return packet
        if trace.get("stop_reason") in {"cancelled", "deadline_exceeded", "budget_exhausted"}:
            return result
        readiness = trace.get("business_readiness", {})
        messages = {"disabled": "实时查询服务尚未启用", "credential_missing": "实时查询服务尚未完成配置",
                    "not_configured": "目前没有接入实时查询服务", "discovery_failed": "这次未能连接查询服务",
                    "no_allowed_tools": "当前没有可用的查询接口", "schema_invalid": "查询接口暂不可用",
                    "provider_failed": "供应商这次没有返回可用数据", "business_failed": "本次请求未取得有效报价",
                    "invalid_endpoint": "查询服务地址尚未配置正确", "timeout": "查询超时", "protocol_failed": "这次返回的数据无法核实",
                    "configuration_conflict": "查询入口配置冲突，暂时无法查询", "entry_missing": "查询服务暂时无法启动",
                    "invalid_arguments": "查询参数未通过校验，这次没有取得结果",
                    "empty_result": "按此次条件没有查到匹配结果", "unpriced": "查到候选，但没有可核实的价格"}
        subject = {"hotel": ("hotel_search", "酒店"), "rail": ("get-tickets", "铁路"),
                   "flight": ("search_flights", "航班"), "route": ("route", "地图路线")}.get(query.get("kind"))
        if (subject and not task_state.composite and not result.get("evidence_ids")
                and result["state"] in {"partial", "failed"} and readiness.get(subject[0]) in messages):
            reason = messages[readiness[subject[0]]]
            if any(r.get("name") == subject[0] and r.get("error") == "timeout" for r in tools):
                reason = "这次查询超时"
            text = f"{subject[1]}{reason}。"
            if query["kind"] == "rail" and readiness[subject[0]] == "empty_result":
                text = "按这次的日期和站点，未查到可用的车次或二等座报价。"
            if query["kind"] == "hotel" and re.search(r"贵阳|甲秀楼", question):
                text = "如果打算在贵阳市区连住，可以先看甲秀楼附近，再按每天的出发地点选位置。" + text + "实时房价和整段库存还需确认。"
            return reply(run_id, "partial", text, "answer", trace)
        if task_state.composite and readiness and not result.get("evidence_ids") and result["state"] == "partial":
            labels = {"hotel_search": "酒店", "get-tickets": "铁路", "search_flights": "航班", "route": "地图路线"}
            gaps = [label + messages[readiness[key]] for key, label in labels.items() if readiness.get(key) in messages]
            if gaps:
                from .task_state import CAPABILITIES
                requested_tools = {CAPABILITIES[goal][1] for goal in task_state.goals if goal in CAPABILITIES}
                gaps.extend(label + "尚未取得本轮查询结果" for key, label in labels.items()
                            if readiness.get(key) == "ready" and key in requested_tools)
            if gaps and all(goal in {"rail.tickets", "flight.search", "hotel.search", "map.route"} for goal in task_state.goals):
                return reply(run_id, "partial", "；".join(gaps) + "。", "answer", trace)
        if trace.get("stop_reason") in HARD_STOPS:
            return result
        if quotes and re.search(r"航班|机票", question) and re.search(r"住宿|酒店", question):
            missing = []
            for name, service, label in (("search_flights", "flights", "航班"), ("hotel_search", "rollinggo", "酒店")):
                if any(row.get("name") == name and row.get("status") == "PASS" for row in tools):
                    continue
                attempts = [row for row in provider_log if row["service"] == service]
                failures = [row for row in tools if row.get("name") == name]
                discovery = next((row for row in discoveries if row["service"] == service), {})
                codes = {row.get("error") for row in [*attempts, *failures, discovery]}
                if "timeout" in codes:
                    missing.append(label + "服务超时")
                elif name not in trace.get("exposed_tools", {}).values():
                    missing.append(label + "查询工具暂不可用")
                else:
                    missing.append(label + "尚未取得可用结果")
            if missing and (result["state"] != "needs_input" or any(row.get("status") == "FAIL" for row in tools)):
                packet = reply(run_id, "partial", partial_from_observations(tools, ending="；".join(missing) + "。"),
                               "answer", trace, missing, result["evidence_ids"])
                packet["_composed_source"] = "verified_fallback"
                return packet
        if bound.get("required_tool") == "hotel_search":
            hit = next((item for item in tools if item.get("name") == "hotel_search" and item.get("status") == "PASS"), None)
            if hit:
                from .hotel_delivery import grounded_hotel

                ref = hit.get("observation_evidence_id")
                natural = None
                guard = trace.get("answer_guard")
                facts = partial_from_observations([hit], ending="").strip()
                if self.draft and guard in {None, "unverified_stay_total"}:
                    draft, kind, refs = self.draft
                    if ref and refs == {ref} and kind in {"answer", "partial"}:
                        # The numbered block is already trusted and grounded_hotel adds
                        # any missing details itself. Validate only the model's own prose.
                        natural = grounded_hotel(draft.replace(facts, "", 1).strip(), hit["observed"])
                if natural is None:
                    text = facts
                    gap = delivery_gap(guard, text)
                    if gap:
                        text += "\n" + gap
                else:
                    text = natural
                packet = reply(run_id, "partial", text, "hotel_candidates", trace,
                               result["uncertainties"], [ref] if ref else [])
                packet["_composed_source"] = ("verified_fallback" if natural is None else
                                              "agent_repaired" if guard else "agent")
                packet["result"].update(hit["observed"])
                return packet
            if result["state"] != "needs_input":
                return reply(run_id, "partial", "本轮未查到符合入住条件的酒店房型或价格。请核对入住日期和房间要求后再试。",
                             "answer", trace)
        if not task_state.composite and (map_parameters or query["kind"] == "rail" and rail_only_intent(question)):
            name = "route" if map_parameters else RAIL_TICKETS
            hit = [item for item in tools if item.get("name") == name and item.get("status") == "PASS"]
            if hit:
                text = partial_from_observations(hit, ending="").strip()
                return reply(run_id, "completed", text, "answer", trace,
                             evidence_ids=[item["observation_evidence_id"] for item in hit
                                           if item.get("observation_evidence_id")])
            if map_parameters or (
                result["state"] != "needs_input" and not any(item.get("error") == "out_of_window" for item in tools)
            ):
                label = "该路线的耗时" if map_parameters else "可用的车次或二等座报价"
                route = map_parameters or bound.get("rail", {})
                params = next((row["parameters"] for row in reversed(tools)
                               if row.get("name") == name and row.get("parameters")), {})
                points = [params.get(key) or route.get(key) for key in ("origin", "destination")]
                context_label = " → ".join(value for value in points if isinstance(value, str))
                day = params.get("date", "")
                failed = next((row.get("error") for row in reversed(tools) if row.get("name") == name), None)
                reason = {"timeout": "供应商查询超时", "empty": "该条件下没有匹配结果",
                          "authorization": "工具未获授权"}.get(failed, "请核对条件后再试")
                return reply(run_id, "partial", f"{day} {context_label}：本轮未查到{label}，{reason}。".strip(), "answer", trace)
        if task_state.composite and result.get("result", {}).get("kind") != "candidate_choices":
            rendered = partial_from_observations(tools, ending="").strip()
            incomplete = [goal for goal in task_state.goals.values() if goal.status != "satisfied"]
            notice_reported = any(row.get("name") == NOTICE_NAME and
                                  (row.get("observed") or row.get("status") == "FAIL") for row in tools)
            missing = [goal.deliverable for goal in incomplete if goal.status != "partial"
                       and not (goal.capability_ids == ["notice.verify"] and notice_reported)]
            suffix = "这次没查到可用结果：" + "、".join(missing) + "。" if missing else ""
            if cited_read:
                if incomplete and result["state"] == "completed":
                    result["state"] = "partial"
                if suffix:
                    result["assistant_text"] += "\n" + suffix
                return result
            if incomplete or rendered:
                gap = delivery_gap(trace.get("answer_guard"), rendered)
                text = "\n".join(part for part in (rendered, gap, suffix) if part)
                evidence = [row["observation_evidence_id"] for row in tools if row.get("observation_evidence_id")]
                state = "partial" if incomplete else result["state"]
                packet = reply(run_id, state, text, "answer", trace, result["uncertainties"], evidence)
                packet["_composed_source"] = "verified_fallback"
                return packet
        return result
