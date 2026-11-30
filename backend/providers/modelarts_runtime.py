"""ModelArts MaaS V2 transport for the single travel chat agent."""
from .radeon_runtime import RadeonRuntime


MODELARTS_ENDPOINT = "https://api.modelarts-maas.com/v2/chat/completions"
MODELARTS_MODEL = "deepseek-v4.1-flash-1017"
MODELARTS_REASONING_TOKEN_RESERVE = 4096


class ModelArtsRuntime(RadeonRuntime):
    provider = "modelarts"
    endpoint = MODELARTS_ENDPOINT
    model_id = MODELARTS_MODEL

    def _body(self, messages, max_tokens, *, stream, reasoning_effort=None):
        body = super()._body(messages, max_tokens, stream=stream, reasoning_effort=reasoning_effort)
        body["thinking"] = {
            "type": "disabled" if body.get("reasoning_effort") == "none" else "enabled",
        }
        if body["thinking"]["type"] == "enabled":
            # MaaS counts reasoning and the requested response in the same output limit.
            body["max_tokens"] += MODELARTS_REASONING_TOKEN_RESERVE
        return body
