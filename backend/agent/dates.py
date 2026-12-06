"""Beijing civil dates and the reference instant of a formal chat turn."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import re
from zoneinfo import ZoneInfo

BEIJING = ZoneInfo("Asia/Shanghai")
_TURN_TIME = ContextVar("travel_turn_time", default=None)

_DATE = r"(?:(?:[1-9]\d{3})\s*[年/-]\s*)?\d{1,2}\s*[月/-]\s*\d{1,2}(?:\s*[日号]|(?!\d))"
_WEEKDAY = r"(?:(?:本|这|下)?周|(?:本|这|下)?星期)[一二三四五六日天]"
_RELATIVE = {"昨日": -1, "昨天": -1, "今天": 0, "今日": 0, "明天": 1, "明日": 1, "后天": 2}
DATE_TOKEN = rf"(?:{_DATE}|{_WEEKDAY}|{'|'.join(_RELATIVE)})"
_SPAN = re.compile(
    rf"(?<!\d)(?P<start>{DATE_TOKEN})"
    rf"(?:\s*(?:至|到|[~～—–])\s*(?P<end>{DATE_TOKEN}|\d{{1,2}}\s*[日号]))?"
)
_URL = re.compile(r"https?://[^\s，。；、！？）】「」<>\"']+", re.IGNORECASE)


def _system_now():
    return datetime.now(timezone.utc)


def clock(fallback=None):
    instant = _TURN_TIME.get()
    if instant is None:
        instant = (fallback or _system_now)()
    if instant.utcoffset() is None:
        raise ValueError("travel clock must include a timezone")
    return instant.astimezone(BEIJING)


@contextmanager
def use_time(instant):
    if instant.utcoffset() is None:
        raise ValueError("travel clock must include a timezone")
    token = _TURN_TIME.set(instant)
    try:
        yield
    finally:
        _TURN_TIME.reset(token)


@dataclass(frozen=True)
class DateSpan:
    start: date
    end: date
    offset: int
    stop: int

    def includes(self, day):
        return self.start <= day <= self.end


def day_value(raw, now, *, start=None):
    if now.utcoffset() is None:
        raise ValueError("travel clock must include a timezone")
    today = now.astimezone(BEIJING).date()
    if raw in _RELATIVE:
        return today + timedelta(days=_RELATIVE[raw])
    if re.fullmatch(_WEEKDAY, raw):
        weekday = "一二三四五六日".index(raw[-1].replace("天", "日"))
        delta = weekday - today.weekday()
        if raw.startswith("下"):
            delta += 7
        elif not raw.startswith(("本", "这")):
            delta %= 7
        return today + timedelta(days=delta)
    pieces = [int(item) for item in re.findall(r"\d+", raw)]
    if len(pieces) == 3:
        return date(*pieces)
    if len(pieces) == 2:
        year = start.year + (pieces[0] < start.month) if start else today.year
        return date(year, *pieces)
    if len(pieces) == 1 and start is not None:
        return date(start.year, start.month, pieces[0])
    raise ValueError("unrecognized travel date")


def date_spans(text, *, now=None):
    now = clock() if now is None else now
    plain = _URL.sub(lambda match: " " * len(match[0]), text)
    result = []
    for match in _SPAN.finditer(plain):
        try:
            start = day_value(match["start"], now)
            end = day_value(match["end"], now, start=start) if match["end"] else start
        except ValueError:
            continue
        if end >= start:
            result.append(DateSpan(start, end, match.start(), match.end()))
    return tuple(result)


def question_dates(text, *, now=None):
    return {day.isoformat() for span in date_spans(text, now=now) for day in (span.start, span.end)}


def without_dates(text):
    plain = _URL.sub(lambda match: " " * len(match[0]), text)
    for match in reversed(tuple(_SPAN.finditer(plain))):
        text = text[:match.start()] + text[match.end():]
    return text
