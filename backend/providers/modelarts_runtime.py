"""ModelArts MaaS transport for the single travel chat agent."""
from dataclasses import dataclass

from .radeon_runtime import CHAT_REASONING_EFFORTS, RadeonRuntime


MODELARTS_ENDPOINT = "https://api.modelarts-maas.com/v2/chat/completions"
MODELARTS_MODEL = "deepseek-v4.1-flash-1017"
MODELARTS_REASONING_TOKEN_RESERVE = 4096


@dataclass(frozen=True)
class CompletionBudget:
    visible_tokens: int
    reasoning_reserve: int
    provider_max_tokens: int
    reasoning_effort: str | None


class ModelArtsRuntime(RadeonRuntime):
    provider = "modelarts"
    endpoint = MODELARTS_ENDPOINT
    model_id = MODELARTS_MODEL
    _turn_reasoning_efforts = (*CHAT_REASONING_EFFORTS, "none")

    def __init__(self, key, *, provider_max_output_tokens=None, **options):
        super().__init__(key, **options)
        if provider_max_output_tokens is None:
            provider_max_output_tokens = self._max_output_tokens + MODELARTS_REASONING_TOKEN_RESERVE
        if type(provider_max_output_tokens) is not int or provider_max_output_tokens < 1:
            raise ValueError("provider_max_output_tokens must be a positive integer")
        self._provider_max_output_tokens = provider_max_output_tokens

    def completion_budget(self, requested, *, reasoning_effort=None, answer_phase=False, final_repair=False):
        if type(requested) is not int or not 1 <= requested <= self._max_output_tokens:
            raise ValueError("max_tokens must be an integer within the configured output limit")
        effort = self._reasoning_effort if reasoning_effort is None else reasoning_effort
        reserve = 0 if effort == "none" else MODELARTS_REASONING_TOKEN_RESERVE
        provider_total = requested + reserve
        visible = requested
        if (answer_phase or final_repair) and reserve:
            # MaaS has a combined cap, so the phase's allocation is a planning
            # estimate. Use enhanced reasoning without increasing the wire cap.
            effort = "low"
            visible = min(requested * 2, self._max_output_tokens, provider_total)
        budget = CompletionBudget(visible, provider_total - visible, provider_total, effort)
        self._validate_completion_budget(budget)
        return budget

    def _validate_completion_budget(self, budget):
        if (not isinstance(budget, CompletionBudget)
                or type(budget.visible_tokens) is not int or not 1 <= budget.visible_tokens <= self._max_output_tokens
                or type(budget.reasoning_reserve) is not int or budget.reasoning_reserve < 0
                or type(budget.provider_max_tokens) is not int
                or budget.provider_max_tokens != budget.visible_tokens + budget.reasoning_reserve
                or budget.reasoning_effort not in (*self._turn_reasoning_efforts, "minimal", None)
                or (budget.reasoning_effort == "none" and budget.reasoning_reserve)):
            raise ValueError("Invalid ModelArts completion budget")
        if budget.provider_max_tokens > self._provider_max_output_tokens:
            raise ValueError("max_tokens exceeds the configured provider output limit")

    def _body(self, messages, max_tokens, *, stream, reasoning_effort=None, completion_budget=None):
        budget = completion_budget
        if budget is None:
            budget = self.completion_budget(max_tokens, reasoning_effort=reasoning_effort)
        else:
            self._validate_completion_budget(budget)
        body = super()._body(messages, budget.visible_tokens, stream=stream, reasoning_effort=budget.reasoning_effort)
        body["max_tokens"] = budget.provider_max_tokens
        body["thinking"] = {"type": "disabled" if budget.reasoning_effort == "none" else "enabled"}
        return body
