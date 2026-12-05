"""Decode and publish only the safely displayable prefix of streamed model text."""
import asyncio
import json
from unicodedata import category
from uuid import uuid4

from .protocol import FINAL_TEXT_LIMIT

_DECODER = json.JSONDecoder()
_ESCAPES = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
_PUNCTUATION = " ，。；：！？、‘’“”《》【】（）…—·.,!?%()-+±℃\n\t"
_MAX_PREFIX = FINAL_TEXT_LIMIT * 12


class JsonTextReader:
    """Read the first top-level text value, leaving full validation to decode_final."""

    def __init__(self):
        self.buffer = ""
        self.state = "object"
        self.key = None

    def feed(self, fragment):
        if self.state == "done":
            return ""
        self.buffer += fragment
        if len(self.buffer) > _MAX_PREFIX:
            self.state = "done"
            self.buffer = ""
            return ""
        while self.state != "text":
            self.buffer = self.buffer.lstrip()
            if not self.buffer:
                return ""
            if self.state in {"object", "colon"}:
                marker = "{" if self.state == "object" else ":"
                if not self.buffer.startswith(marker):
                    return self._stop()
                self.buffer = self.buffer[1:]
                self.state = "key" if marker == "{" else "value"
                continue
            if self.state == "key" and self.buffer[0] != '"':
                return self._stop()
            if self.state == "value" and self.key == "text":
                if self.buffer[0] != '"':
                    return self._stop()
                self.buffer = self.buffer[1:]
                self.state = "text"
                break
            try:
                value, end = _DECODER.raw_decode(self.buffer)
            except (ValueError, RecursionError):
                return ""
            if self.state == "key":
                self.key = value
                self.buffer = self.buffer[end:]
                self.state = "colon"
                continue
            tail = self.buffer[end:].lstrip()
            if not tail:
                return ""
            if tail[0] != ",":
                return self._stop()
            self.buffer = tail[1:]
            self.state = "key"
        return self._text()

    def _stop(self):
        self.state = "done"
        self.buffer = ""
        return ""

    def _text(self):
        decoded = []
        offset = 0
        while offset < len(self.buffer):
            char = self.buffer[offset]
            if char == '"':
                self._stop()
                return "".join(decoded)
            if char == "\\":
                try:
                    item = self._escape(offset)
                except ValueError:
                    return self._stop()
                if item is None:
                    break
                char, length = item
                offset += length
            else:
                if ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF:
                    return self._stop()
                offset += 1
            decoded.append(char)
        self.buffer = self.buffer[offset:]
        return "".join(decoded)

    def _escape(self, offset):
        suffix = self.buffer[offset:]
        if len(suffix) < 2:
            return None
        char = suffix[1]
        if char in _ESCAPES:
            return _ESCAPES[char], 2
        if char != "u":
            raise ValueError("invalid JSON escape")
        if len(suffix) < 6:
            return None
        code = json.loads('"' + suffix[:6] + '"')
        if 0xD800 <= ord(code) <= 0xDBFF:
            if len(suffix) < 12:
                return None
            pair = json.loads('"' + suffix[:12] + '"')
            if len(pair) != 1 or not 0x10000 <= ord(pair) <= 0x10FFFF:
                raise ValueError("invalid JSON surrogate pair")
            return pair, 12
        if 0xDC00 <= ord(code) <= 0xDFFF:
            raise ValueError("invalid JSON surrogate")
        return code, 6


def safe_prefix(text, secrets):
    # Preview common natural-language characters only. Buffer URLs, ASCII
    # words, credentials and other structured text for the checked terminal.
    limit = next((i for i, char in enumerate(text)
                  if not (char in _PUNCTUATION or char.isdecimal() or
                          (not char.isascii() and category(char) in {"Lo", "So"}))), len(text))
    for secret in secrets:
        if not secret:
            continue
        index = text.find(secret)
        if index >= 0:
            limit = min(limit, index)
        tail = text[:limit]
        for size in range(min(len(tail), len(secret) - 1), 0, -1):
            if tail.endswith(secret[:size]):
                limit -= size
                break
    return text[:limit]


class AnswerStream:
    """One bounded candidate buffer per run. Only persisted events reach SSE."""

    def __init__(self, emit, secrets=(), *, delay=.075, threshold=256):
        self.emit = emit
        self.secrets = secrets
        self.delay = delay
        self.threshold = threshold
        self.lock = asyncio.Lock()
        self.answer_id = None
        self.published = ""
        self.pending = ""
        self.timer = None
        self.sent = 0
        self.events = 0
        self.first_delta_ms = None
        self.fragments = 0
        self.write_error = None

    def begin(self, *, step, attempt, visible):
        answer_id = self.answer_id = uuid4().hex
        self.published = ""
        self.pending = ""
        reader = JsonTextReader()
        decoded = ""
        loop = asyncio.get_running_loop()
        started = loop.time()

        async def content(fragment):
            nonlocal decoded
            if not visible or self.answer_id != answer_id:
                return
            async with self.lock:
                self._check_write_error()
                if self.answer_id != answer_id or self.events >= 160 or len(decoded) >= FINAL_TEXT_LIMIT:
                    return
                plain = reader.feed(fragment)
                if not plain:
                    return
                self.fragments += 1
                decoded += plain[:FINAL_TEXT_LIMIT - len(decoded)]
                safe = safe_prefix(decoded, self.secrets)
                fresh = safe[len(self.published) + len(self.pending):]
                if not fresh or self.sent + len(self.pending) >= FINAL_TEXT_LIMIT * 2:
                    return
                self.pending += fresh[:FINAL_TEXT_LIMIT * 2 - self.sent - len(self.pending)]
                if not self.published:
                    if not self.pending.strip():
                        return
                    await self.emit("answer.started", {"answer_id": answer_id, "step": step,
                                                       "attempt": attempt, "mode": "stream"})
                    self.first_delta_ms = self.first_delta_ms if self.first_delta_ms is not None else round(
                        (loop.time() - started) * 1000)
                    await self._flush()
                elif len(self.pending) >= self.threshold:
                    await self._flush()
                elif self.timer is None:
                    self.timer = asyncio.create_task(self._scheduled_flush())

        return content

    def _cancel_timer(self):
        timer, self.timer = self.timer, None
        if timer is not None and timer is not asyncio.current_task():
            if timer.done():
                if not timer.cancelled():
                    timer.result()
            else:
                timer.cancel()

    async def _flush(self):
        self._cancel_timer()
        while self.pending and self.events < 160:
            delta = self.pending[:self.threshold]
            await self.emit("answer.delta", {"answer_id": self.answer_id, "delta": delta})
            self.pending = self.pending[len(delta):]
            self.published += delta
            self.sent += len(delta)
            self.events += 1
        self.pending = ""

    async def _scheduled_flush(self):
        await asyncio.sleep(self.delay)
        async with self.lock:
            try:
                await self._flush()
            except Exception as error:
                self.write_error = error

    def _check_write_error(self):
        if self.write_error is not None:
            error, self.write_error = self.write_error, None
            raise error

    async def flush(self):
        async with self.lock:
            self._check_write_error()
            if self.published:
                await self._flush()

    async def reset(self, reason):
        async with self.lock:
            self._cancel_timer()
            self.write_error = None
            answer_id, self.answer_id = self.answer_id, None
            self.pending = ""
            if self.published:
                self.published = ""
                await self.emit("answer.reset", {"answer_id": answer_id, "reason": reason})

    def summary(self):
        return {"first_candidate_delta_ms": self.first_delta_ms, "provider_text_fragments": self.fragments,
                "delta_events": self.events, "published_characters": self.sent}
