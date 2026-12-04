"""Stop decisions and diagnostics shared by the chat loop and its service."""
import json

DEFAULT_NO_PROGRESS_LIMIT = 2
HARD_STOPS = frozenset({"no_progress", "budget_exhausted", "deadline_exceeded", "cancelled"})


def _goal_signature(task_state):
    if task_state is None:
        return ()
    return tuple((key, goal.status, tuple(goal.missing_slots), tuple(goal.depends_on),
                  goal.blocked_reason, json.dumps(goal.known_slots, sort_keys=True, ensure_ascii=False))
                 for key, goal in task_state.goals.items())


class DecisionProgress:
    def __init__(self, task_state, aliases, limit):
        self.goals = _goal_signature(task_state)
        self.aliases = set(aliases)
        self.actions = set()
        self.streak = 0
        self.limit = limit

    def stalled(self, task_state, aliases, tool_rows=(), skill_reads=()):
        goals = _goal_signature(task_state)
        actions = {(tool["name"], tool["arguments_sha256"]) for tool in tool_rows
                   if tool.get("status") == "PASS" and tool.get("arguments_sha256")}
        actions.update((row["skill_id"], row["content_hash"]) for row in skill_reads)
        uncovered = set(aliases) - self.aliases
        if goals != self.goals or uncovered or actions - self.actions:
            self.streak = 0
        else:
            self.streak += 1
        self.goals = goals
        self.aliases.update(aliases)
        self.actions.update(actions)
        return self.streak >= self.limit


def unfinished_goals(task_state):
    if task_state is None:
        return []
    return [{"goal_id": goal.goal_id, "task": goal.deliverable, "capability_ids": goal.capability_ids,
             "status": goal.status, "blocked_reason": goal.blocked_reason, "missing_slots": goal.missing_slots}
            for goal in task_state.goals.values() if goal.status not in {"satisfied", "cancelled"}]


def finish_trace(result, task_state):
    trace = result.setdefault("trace", {})
    pending = trace["unfinished_goals"] = unfinished_goals(task_state)
    if trace.get("stop_reason"):
        return
    state = result.get("state", result.get("status"))
    if state == "needs_input" or (state == "partial" and pending and all(g["status"] == "needs_input" for g in pending)):
        reason = "needs_user_input"
    elif state == "failed":
        reason = "unrecoverable_error"
    elif pending or state == "partial":
        reason = "no_available_capability"
    else:
        reason = "goals_satisfied"
    trace["stop_reason"] = reason


def missing_goal_text(pending):
    details = {
        "hotel_detail_missing": "房型详情未完整返回",
        "hotel_terms_missing": "入住总价或退改条款待核实",
        "user_choice_required": "需要你选择上下车点",
        "notice_timeout": "公告来源查询超时",
        "notice_conflict": "原文有冲突",
        "capability_unavailable": "查询能力当前不可用",
        "empty_result": "没有匹配结果",
        "dependency_cancelled": "依赖的任务已取消",
        "evidence_unavailable": "之前的回执已失效",
    }

    def detail(row):
        reason = row["blocked_reason"]
        if reason == "missing_user_input" and row.get("missing_slots"):
            return "还缺" + "、".join(row["missing_slots"])
        return details.get(reason, "待核实")

    return "、".join(f"{row['task']}（{detail(row)}）" for row in pending)
