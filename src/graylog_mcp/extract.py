"""Numbers and words read out of the log text: ``aggregate kind='extract'``.

For values Graylog cannot aggregate because they are in the message, not in a field. The matching lines are read in
large pages, each is redacted whole, and the patterns read their values from the redacted text: a value is never seen
apart from the words that make it sensitive.
"""

from __future__ import annotations

import asyncio
import math
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from graylog_mcp.backends.base import MessagePage, MessageQuery, RawMessage
from graylog_mcp.shaping import truncate
from graylog_mcp.timerange import format_ts
from graylog_mcp.tools import App, ToolInputError, _header, _range, _wildcard_help, apply_focus

PAGE = 2000  # Graylog returns 2,000 lines about as fast as 500
TEXT_CHARS = 20_000  # of one message
MAX_PATTERNS = 5
MAX_CAPTURE = 500
ATTEMPTS = 20  # occurrences of a pattern's first literal tried in one line
NUMERIC_SHARE = 0.9  # of a capture's values that must be numbers for it to be measured
TOP_VALUES = 5
SORTS = ("count", "p50", "p95", "max", "sum")

_CAPTURE = re.compile(r"(?<!\\)<([A-Za-z_]\w*)>")
# ends a capture nothing follows in its pattern
_END = re.compile(r"""[\s"',;&|()\[\]{}<>]""")
_NUMBER = re.compile(r"([-+]?\d+(?:\.\d+)?)\s*([A-Za-zµ%]{0,2})")
_TO_MS = {"ns": 1e-6, "us": 1e-3, "µs": 1e-3, "ms": 1.0, "s": 1000.0}
_SCHEME = re.compile(r"^[A-Za-z][\w+.-]*://")
_ID_SEGMENT = re.compile(r"\d+|[0-9a-fA-F]{8}-[0-9a-fA-F-]{27}|(?=\D*\d)[0-9a-fA-F]{12,}")


# ----------------------------------------------------------------------------- patterns


@dataclass(frozen=True)
class Pattern:
    """Literal text with ``<name>`` captures. Matched by looking for each literal in turn, never by backtracking: the
    pattern comes from the model, and a slow one would hold up every session of a shared server."""

    literals: tuple[str, ...]  # one more than names: before, between and after the captures
    names: tuple[str, ...]

    @staticmethod
    def parse(text: str) -> Pattern:
        parts = _CAPTURE.split(text)
        literals = tuple(p.replace("\\<", "<") for p in parts[::2])
        names = tuple(parts[1::2])
        kept = [n for n in names if n != "_"]
        if not kept:
            raise ToolInputError(
                f"pattern {text!r} captures nothing: write the text around a value and <name> in its place, "
                'as in "took=<ms>ms"'
            )
        if len(set(kept)) < len(kept):
            raise ToolInputError(f"pattern {text!r} uses the same name twice")
        if any(not lit for lit in literals[1:-1]):
            raise ToolInputError(f"pattern {text!r}: there must be text between two captures")
        return Pattern(literals, names)

    def find(self, text: str) -> dict[str, str] | None:
        start = 0
        for _ in range(ATTEMPTS):
            at = text.find(self.literals[0], start)
            if at < 0:
                return None
            found = self._match(text, at + len(self.literals[0]))
            if found is not None:
                return found
            if not self.literals[0]:  # starts with a capture: only at the beginning of the line
                return None
            start = at + 1
        return None

    def _match(self, text: str, pos: int) -> dict[str, str] | None:
        found: dict[str, str] = {}
        for name, after in zip(self.names, self.literals[1:], strict=True):
            if after:
                end = text.find(after, pos, pos + MAX_CAPTURE + len(after))
                value, next_pos = text[pos:end], end + len(after)
            elif text[pos : pos + 1] == '"':
                end = text.find('"', pos + 1, pos + 1 + MAX_CAPTURE)
                value, next_pos = text[pos + 1 : end], end + 1
            else:
                ended = _END.search(text, pos, pos + MAX_CAPTURE)
                end = ended.start() if ended else min(len(text), pos + MAX_CAPTURE)
                value, next_pos = text[pos:end], end
            if end < 0 or not value or "\n" in value:
                return None
            if name != "_":
                found[name] = value
            pos = next_pos
        return found


def _is_id(segment: str) -> bool:
    if _ID_SEGMENT.fullmatch(segment):
        return True
    return len(segment) >= 6 and 2 * sum(c.isdigit() for c in segment) >= len(segment)  # an order code


def route(value: str) -> str:
    """A path or URL with its query string dropped and its ids replaced, so one route is one value."""
    if "/" not in value:
        return value
    scheme = _SCHEME.match(value)
    head = scheme.group(0) if scheme else ""
    path = re.split(r"[?#]", value[len(head) :], maxsplit=1)[0]
    return head + "/".join("{id}" if _is_id(seg) else seg for seg in path.split("/"))


# ----------------------------------------------------------------------------- statistics


@dataclass
class _Values:
    numbers: list[tuple[float, str]] = field(default_factory=list)  # with their unit
    words: Counter[str] = field(default_factory=Counter)
    seen: int = 0

    def add(self, value: str) -> None:
        self.seen += 1
        self.words[value] += 1
        if m := _NUMBER.fullmatch(value):
            self.numbers.append((float(m.group(1)), m.group(2)))

    @property
    def numeric(self) -> bool:
        return bool(self.numbers) and len(self.numbers) >= NUMERIC_SHARE * self.seen

    def stats(self) -> dict[str, Any]:
        units = Counter(unit for _, unit in self.numbers)
        out: dict[str, Any] = {}
        if len(units) > 1 and all(u in _TO_MS for u in units):
            numbers, unit = [n * _TO_MS[u] for n, u in self.numbers], "ms"
        else:
            unit = units.most_common(1)[0][0]
            numbers = [n for n, u in self.numbers if u == unit]
        numbers.sort()
        out["count"] = len(numbers)
        if unit:
            out["unit"] = unit
        if len(numbers) < self.seen:
            out["left_out"] = self.seen - len(numbers)  # not a number, or in another unit
        out.update(min=_short(numbers[0]), avg=_short(sum(numbers) / len(numbers)))
        out.update({f"p{p}": _short(numbers[math.ceil(p / 100 * len(numbers)) - 1]) for p in (50, 95, 99)})
        out.update(max=_short(numbers[-1]), sum=_short(sum(numbers)))
        return out

    def top(self) -> dict[str, Any]:
        shown = [{"value": v, "count": n} for v, n in self.words.most_common(TOP_VALUES)]
        return {"distinct": len(self.words), "top": shown}


def _short(n: float) -> int | float:
    rounded = round(n, 3)
    return int(rounded) if rounded == int(rounded) else rounded


@dataclass
class _Group:
    count: int = 0
    values: dict[str, _Values] = field(default_factory=dict)

    def add(self, found: dict[str, str]) -> None:
        self.count += 1
        for name, value in found.items():
            self.values.setdefault(name, _Values()).add(value)


@dataclass
class _Reading:
    """What the patterns found in the lines read so far."""

    app: App
    patterns: list[Pattern]
    group_by: str | None
    read: int = 0
    total: _Group = field(default_factory=_Group)
    groups: dict[str, _Group] = field(default_factory=dict)
    unmatched: str | None = None
    oldest: str | None = None
    seen: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.captured = {n for p in self.patterns for n in p.names}

    def add(self, messages: Iterable[RawMessage]) -> None:
        """Runs in a thread: redacting thousands of lines takes seconds of CPU."""
        for msg in messages:
            key = f"{msg.index}/{msg.id}"
            if msg.id and key in self.seen:  # lines that arrive between two pages shift the second one
                continue
            self.seen.add(key)
            self.read += 1
            ts = msg.fields.get("timestamp")
            if isinstance(ts, str) and (self.oldest is None or ts < self.oldest):
                self.oldest = ts
            text = self.app.redactor.text(str(msg.fields.get("message") or "")[:TEXT_CHARS])
            found = self._values(text)
            if not found:
                self.unmatched = self.unmatched or text
                continue
            self.total.add(found)
            if self.group_by is not None:
                group = self._group(found, msg)
                if group is not None:
                    self.groups.setdefault(group, _Group()).add(found)

    def _values(self, text: str) -> dict[str, str]:
        found: dict[str, str] = {}
        for pattern in self.patterns:
            found.update(pattern.find(text) or {})
        redact = self.app.redact_key
        # again on its own: cutting a value out of its line can complete a shape the line did not have
        return {n: route(str(redact(n, v))) for n, v in found.items()}

    def _group(self, found: dict[str, str], msg: RawMessage) -> str | None:
        if self.group_by in self.captured:
            return found.get(self.group_by or "")
        value = msg.fields.get(self.group_by or "")
        return None if value in (None, "") else route(str(self.app.redact_key(self.group_by or "", value)))


# ----------------------------------------------------------------------------- the operation


async def _read(app: App, reading: _Reading, search: Any, cap: int) -> int | None:
    """Read up to ``cap`` lines, newest first; the number that match when Graylog reports it."""
    sem = asyncio.Semaphore(app.config.limits.sample_concurrency)
    adding = asyncio.Lock()  # pages are read together but added one at a time

    async def page(offset: int) -> MessagePage:
        async with sem:
            found: MessagePage = await search(min(PAGE, cap - offset), offset)
            async with adding:
                await asyncio.to_thread(reading.add, found.messages)
            return found

    first = await page(0)
    if first.total is not None:
        await asyncio.gather(*(page(o) for o in range(PAGE, min(first.total, cap), PAGE)))
        return first.total
    offset, last = PAGE, first
    while len(last.messages) == PAGE and offset < cap:
        last = await page(offset)
        offset += PAGE
    return None


async def extract_values(
    app: App,
    patterns: list[str],
    query: str = "*",
    range: str | None = "1h",
    from_time: str | None = None,
    to_time: str | None = None,
    streams: list[str] | None = None,
    group_by: str | None = None,
    sort: str = "count",
    limit: int = 10,
    instance: str | None = None,
) -> dict[str, Any]:
    gl = app.gl(instance)
    if not patterns or len(patterns) > MAX_PATTERNS:
        raise ToolInputError(f"patterns: give 1 to {MAX_PATTERNS}, such as ['took=<ms>ms']")
    if sort not in SORTS:
        raise ToolInputError(f"sort must be one of {', '.join(SORTS)}")
    parsed = [Pattern.parse(p) for p in patterns]
    names = [n for p in parsed for n in p.names if n != "_"]
    if len(set(names)) < len(names):
        raise ToolInputError("two patterns use the same name; give each capture its own")
    tr = _range(gl, range, from_time, to_time, "1h")
    limit = max(1, min(limit, app.config.limits.max_groups))
    cap = app.config.limits.max_extract_lines
    effective, stream_ids, focus = await apply_focus(app, gl, query, streams, about=group_by)
    wanted = ["message", "timestamp"]
    if group_by and group_by not in names:
        wanted.append(await gl.group_field(group_by))
        group_by = wanted[-1]

    async def search(size: int, offset: int) -> MessagePage:
        return await gl.search(MessageQuery(effective, tr, stream_ids, tuple(wanted), limit=size, offset=offset))

    reading = _Reading(app, parsed, group_by)
    async with _wildcard_help(app, gl, effective, tr, stream_ids):
        total = await _read(app, reading, search, cap)

    out = _header(gl, tr, query=query or "*", focus=focus, total=total, read=reading.read)
    out["matched"] = reading.total.count
    if (reading.read >= cap) if total is None else (total > cap):
        since = format_ts(reading.oldest, gl.cfg.tz) if reading.oldest else None
        of = f" of {total}" if total is not None else ""
        out["read_from"] = since
        out["note"] = (
            f"read the newest {reading.read}{of} matching lines; every number is of those lines. Narrow the range or "
            "the query to cover all of them"
        )
    budget = app.budget()
    if not reading.read:
        out["hint"] = "no messages match the query in this range; check it with aggregate kind='count'"
    elif not reading.total.count:
        out["hint"] = "no line matches a pattern; unmatched_line is one that was read, masked as patterns see it"
    if reading.unmatched and reading.total.count < reading.read:
        out["unmatched_line"] = truncate(reading.unmatched, 500)
    budget.take(out)
    values = {}
    for name in names:
        if (v := reading.total.values.get(name)) is not None:
            item = v.stats() if v.numeric and name != group_by else v.top()
            if budget.take({name: item}):
                values[name] = item
    out["values"] = values
    if group_by is not None:
        out["group_by"] = group_by
        out["groups"] = budget.fit(_grouped(reading, names, group_by, sort)[:limit])
        out["other_groups"] = len(reading.groups) - len(out["groups"])
    out["truncated"] = budget.truncated
    return out


def _grouped(reading: _Reading, names: list[str], group_by: str, sort: str) -> list[dict[str, Any]]:
    measured = [n for n in names if n != group_by and (v := reading.total.values.get(n)) is not None and v.numeric]
    if sort != "count" and not measured:
        raise ToolInputError(f"sort={sort!r} needs a captured number, and none of the captures is one")
    rows = []
    for value, group in reading.groups.items():
        row: dict[str, Any] = {"value": truncate(value, 200), "count": group.count}
        for name in measured:
            if (v := group.values.get(name)) is not None and v.numbers:
                stats = v.stats()
                row[name] = {k: stats[k] for k in ("count", "unit", "avg", "p50", "p95", "max", "sum") if k in stats}
        rows.append(row)
    if sort == "count":
        return sorted(rows, key=lambda r: -r["count"])
    return sorted(rows, key=lambda r: -(r.get(measured[0]) or {}).get(sort, -math.inf))
