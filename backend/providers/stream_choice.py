"""Merge the provider's choice-zero stream into a normal chat message."""
import json

from .radeon import RadeonError

MAX_STREAM_FIELD = 256 * 1024
MAX_TOOL_INDEX = 63


def merge_field(old, value, *, snapshot=False):
    if value is None:
        return old
    if not isinstance(value, str):
        raise RadeonError("invalid_response")
    if snapshot:
        if not value.startswith(old):
            raise RadeonError("invalid_response")
        combined = value
    else:
        combined = old + value
    if len(combined) > MAX_STREAM_FIELD:
        raise RadeonError("invalid_response")
    return combined


def arguments_snapshot(old, value):
    # A valid complete object extending the preceding fragments is a recognizable
    # cumulative snapshot. Ordinary equal fragments (e.g. repeated text) still append.
    if not old or not isinstance(value, str) or not value.startswith(old):
        return False
    try:
        return isinstance(json.loads(value), dict)
    except (ValueError, RecursionError):
        return False


class StreamChoice:
    def __init__(self):
        self.content = ""
        self.reasoning = ""
        self.calls = {}
        self.finish_reason = None
        self.usage = None
        self.metadata = {}

    def merge_tool(self, piece, position, snapshot):
        if not isinstance(piece, dict):
            raise RadeonError("invalid_response")
        index = piece.get("index", position if snapshot else None)
        if type(index) is not int or not 0 <= index <= MAX_TOOL_INDEX:
            raise RadeonError("invalid_response")
        fields = piece.get("function") or {}
        if not isinstance(fields, dict):
            raise RadeonError("invalid_response")
        call = self.calls.setdefault(index, {"id": "", "type": "", "function": {"name": "", "arguments": ""}})
        ident, kind = piece.get("id"), piece.get("type")
        prior_id = call["id"]
        repeated_metadata = bool(prior_id and ident == prior_id)
        cumulative_args = arguments_snapshot(call["function"]["arguments"], fields.get("arguments"))
        name, prior_name = fields.get("name"), call["function"]["name"]
        complete_call = (cumulative_args and kind == "function" and isinstance(ident, str)
                         and ident.startswith(prior_id) and isinstance(name, str) and name.startswith(prior_name))
        call["id"] = merge_field(prior_id, ident, snapshot=snapshot or complete_call or repeated_metadata)
        call["type"] = merge_field(call["type"], kind, snapshot=snapshot or complete_call or call["type"] == kind)
        known_name = repeated_metadata and prior_name == name
        call["function"]["name"] = merge_field(prior_name, name, snapshot=snapshot or complete_call or known_name)
        call["function"]["arguments"] = merge_field(
            call["function"]["arguments"], fields.get("arguments"), snapshot=snapshot or cumulative_args
        )

    def consume(self, packet):
        if "error" in packet:
            raise RadeonError("invalid_response")
        for key in ("id", "model"):
            if isinstance(value := packet.get(key), str):
                self.metadata[key] = value
        if isinstance(usage := packet.get("usage"), dict) and usage:
            self.usage = usage
        choices = packet.get("choices", [])
        if not isinstance(choices, list) or any(not isinstance(item, dict) for item in choices):
            raise RadeonError("invalid_response")
        primary = [item for item in choices if item.get("index", 0) == 0]
        if not primary:
            return ""
        if len(primary) != 1 or self.finish_reason is not None:
            raise RadeonError("invalid_response")
        choice = primary[0]
        snapshot = "message" in choice
        delta = choice.get("message" if snapshot else "delta", {})
        if not isinstance(delta, dict):
            raise RadeonError("invalid_response")
        offset = len(self.content)
        self.content = merge_field(self.content, delta.get("content"), snapshot=snapshot)
        self.reasoning = merge_field(self.reasoning, delta.get("reasoning_content"), snapshot=snapshot)
        if (parts := delta.get("tool_calls")) is not None:
            if not isinstance(parts, list):
                raise RadeonError("invalid_response")
            for position, piece in enumerate(parts):
                self.merge_tool(piece, position, snapshot)
        finish = choice.get("finish_reason")
        if finish is not None:
            if finish not in ("stop", "tool_calls", "length"):
                raise RadeonError("invalid_response")
            self.finish_reason = finish
        return "" if self.calls or snapshot else self.content[offset:]

    def payload(self):
        finish = self.finish_reason
        if finish is None:
            raise RadeonError("stream_incomplete")
        calls = [self.calls[index] for index in sorted(self.calls)]
        if finish == "stop" and calls:
            raise RadeonError("invalid_response")
        if finish == "tool_calls":
            if not calls or set(self.calls) != set(range(len(calls))):
                raise RadeonError("invalid_response")
            for call in calls:
                function = call["function"]
                if call["type"] != "function" or not all((call["id"], function["name"], function["arguments"])):
                    raise RadeonError("invalid_response")
        message = {"role": "assistant", "content": self.content or None}
        if self.reasoning:
            message["reasoning_content"] = self.reasoning
        if calls:
            message["tool_calls"] = calls
        return {**self.metadata, "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                "usage": self.usage, "_stream_mode": "stream"}
