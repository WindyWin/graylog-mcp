"""Keeping approved operation sources up to date as the logs and the team's rules change: whether they still fit
(``check``), and what a new source list must not lose on the way (masked values, working monitors)."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from typing import Any

from graylog_mcp.backends.base import COUNT
from graylog_mcp.client import GraylogError, QueryError
from graylog_mcp.config import Monitor, Workload, parse_monitor_rule, workload_dict
from graylog_mcp.explorer import Scope, gate, open_scope
from graylog_mcp.links import validate_links
from graylog_mcp.redact import Redactor
from graylog_mcp.tools import App, ToolInputError, and_queries, escape_field
from graylog_mcp.workloads import errors, validate_numeric_role

# Roles every request line is expected to carry: on less than half of them, the mapping has likely gone stale.
EVERY_REQUEST = ("operation", "service", "method", "latency", "status", "ok", "parent")
MAX_CODES = 10  # error codes listed per source that no failure query counts


def _leaves(value: Any, path: tuple[Any, ...] = ()) -> Iterator[tuple[tuple[Any, ...], str]]:
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _leaves(item, (*path, key))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from _leaves(item, (*path, i))


def restore_masked(redactor: Redactor, active: Sequence[Workload], sources: Any) -> Any:
    """``sources`` with what ``status`` showed masked put back from the approved list, so a list read there and sent
    back keeps its real values. A mark that stands for nothing approved is refused: the server cannot know what it
    hid, and writing the mark would break the query."""
    if not isinstance(sources, list):
        return sources
    originals = [workload_dict(w) for w in active]
    literal: set[str] = set()
    here: dict[tuple[str, tuple[Any, ...]], tuple[str, str]] = {}
    anywhere: dict[str, set[str]] = {}
    for original, shown in zip(originals, redactor.value(originals), strict=True):
        masked = dict(_leaves(shown))
        for path, value in _leaves(original):
            literal.add(value)
            if (seen := masked.get(path)) is not None and seen != value:
                here[original["name"], path] = (seen, value)
                anywhere.setdefault(seen, set()).add(value)

    def restore(value: Any, name: str, path: tuple[Any, ...]) -> Any:
        if isinstance(value, dict):
            return {k: restore(v, name, (*path, k)) for k, v in value.items()}
        if isinstance(value, list):
            return [restore(v, name, (*path, i)) for i, v in enumerate(value)]
        if not isinstance(value, str):
            return value
        if (mine := here.get((name, path))) and mine[0] == value:
            return mine[1]
        if value in literal:
            return value
        if len(found := anywhere.get(value, set())) == 1:
            return next(iter(found))
        if redactor.masked(value):
            where = ".".join(str(p) for p in path)
            raise ToolInputError(
                redactor.text(f"source {name!r}: {where} holds a masked value that stands for nothing approved. ")
                + "Send that setting exactly as status shows it, or change it in the config file by hand."
            )
        return value

    return [restore(source, str(source.get("name", "")) if isinstance(source, dict) else "", ()) for source in sources]


def broken_monitors(monitors: Sequence[Monitor], old: Sequence[Workload], new: Sequence[Workload]) -> list[str]:
    """What the source list ``new`` would stop working for approved monitors that work with ``old``."""
    from graylog_mcp.monitors import _unsupported  # monitors imports configuration, which calls this

    before = {w.name: w for w in old}
    after = {w.name: w for w in new}
    out = []
    for m in monitors:
        was = before.get(m.source)
        if was is None:  # no bound source, or already broken: not this change's doing
            continue
        now = after.get(m.source)
        why = ""
        if now is None or now.kind == "function":
            why = f"source {m.source!r} is gone"
        elif [r for r in ("service", "method") if r in was.fields] != [
            r for r in ("service", "method") if r in now.fields
        ]:
            why = "the source maps service or method differently, so the operation key no longer matches"
        elif was.normalize and not now.normalize and re.search(r"\{(?:id|uuid)\}", m.operation):
            why = "normalize is turned off, so its route template matches nothing"
        else:
            for rule in m.rules:
                kind = parse_monitor_rule(rule)[0]
                if (reason := _unsupported(now, kind)) and not _unsupported(was, kind):
                    why = f"{rule!r}: {reason}"
                    break
        if why:
            out.append(f"{m.operation!r} ({why})")
    return out


async def _check_source(s: Scope, w: Workload, by_name: dict[str, Workload]) -> dict[str, Any]:
    problems: list[str] = []
    warnings: list[str] = []
    out: dict[str, Any] = {"name": w.name, "kind": w.kind, "messages": 0, "problems": problems, "warnings": warnings}
    try:
        q = and_queries(s.query, w.query)
        total = out["messages"] = await s.gl.count(q, s.tr, s.streams)
        if not total:
            problems.append("the query matches no messages")
        else:
            for role, name in w.fields.items():
                n = await s.gl.count(and_queries(q, f"_exists_:{escape_field(name)}"), s.tr, s.streams)
                if not n:
                    problems.append(f"{role} field {name!r} is on none of its messages")
                    continue
                if role in EVERY_REQUEST and n * 2 < total:
                    warnings.append(f"{role} field {name!r} is on only {round(100 * n / total)}% of its messages")
                if role in ("latency", "status"):
                    try:
                        await validate_numeric_role(s, w, role)
                    except ToolInputError as exc:
                        problems.append(str(exc))
            for kind, query in w.failure.items():
                if not await s.gl.count(and_queries(q, query), s.tr, s.streams):
                    warnings.append(f"failure.{kind} matched nothing in this window")
            operation = w.fields["operation"]
            if (await s.aggregate(q, [operation], 1, [COUNT])).sampled is not None:
                problems.append(f"operation field {operation!r} can no longer be grouped exactly")
            code = w.fields.get("code")
            if code and not s.app.redactor.is_sensitive_field(code):
                failed = errors(w)
                rest = and_queries(q, f"_exists_:{escape_field(code)}", f"NOT ({failed})" if failed else None)
                found = await s.aggregate(rest, [code], MAX_CODES, [COUNT])
                if values := [
                    {"value": s.redact(code, r.keys[0]), "requests": int(r.values.get(COUNT.name) or 0)}
                    for r in found.split_missing()[0][:MAX_CODES]
                ]:
                    out["uncounted_codes"] = values
        for match in await validate_links(s, w, by_name) if w.links and total else []:
            what = "routes" if match["by"] == "route" else "trace ids"
            if not match["sampled"]:
                warnings.append(f"link to {match['to']!r}: no {what} to check")
            elif not match["matched"]:
                warnings.append(f"link to {match['to']!r}: none of {match['sampled']} sampled {what} found there")
    except (QueryError, ToolInputError) as exc:
        problems.append(str(exc)[:300])
    except GraylogError as exc:  # a timeout says nothing about the settings
        out["unchecked"] = str(exc)[:300]
    out["state"] = "broken" if problems else "unchecked" if "unchecked" in out else "warning" if warnings else "ok"
    return out


async def _check_monitor(s: Scope, monitor: Monitor, by_name: dict[str, Workload]) -> dict[str, Any] | None:
    """One monitor that needs attention, or ``None``."""
    from graylog_mcp.monitors import _unsupported, resolve_operation

    out = {"operation": monitor.operation, "source": monitor.source}
    if monitor.source and monitor.source not in by_name:
        return {**out, "problem": f"source {monitor.source!r} is not configured"}
    try:
        source, query = await resolve_operation(s, monitor.operation, monitor.source)
        for rule in monitor.rules:
            if reason := _unsupported(source, parse_monitor_rule(rule)[0]):
                return {**out, "problem": f"{rule!r}: {reason}"}
        if not await s.gl.count(and_queries(s.query, query), s.tr, s.streams):
            return {**out, "warning": "no requests of this operation in this window"}
    except (QueryError, ToolInputError) as exc:
        return {**out, "problem": str(exc)[:300]}
    except GraylogError as exc:
        return {**out, "warning": f"could not be checked: {str(exc)[:300]}"}
    return None


async def check(app: App, instance: str | None = None, range: str = "24h") -> dict[str, Any]:
    """Whether the approved sources and monitors still fit the logs of the last ``range``. Searches only.

    Per source ``state`` is ``broken`` (``problems``: no messages, a mapped field gone or no longer numeric, a query
    Graylog refuses), ``warning`` (a field on under half the lines, a failure class or link that matched nothing),
    ``unchecked`` (Graylog did not answer) or ``ok``. ``uncounted_codes`` lists values of the code field on requests
    no failure rule counts: a new business failure shows there first, though many are not failures at all. Only
    monitors that need attention are listed. Costs about as many searches as proposing the sources again."""
    s = await open_scope(app, instance, "*", None, range, None, None)
    by_name = {w.name: w for w in s.gl.cfg.workloads}
    async with gate(s.gl):
        sources = [await _check_source(s, w, by_name) for w in s.gl.cfg.workloads]
        monitors = [found for m in s.gl.cfg.monitors if (found := await _check_monitor(s, m, by_name))]
    return {
        "instance": s.gl.cfg.name,
        "range": s.tr.display(s.gl.cfg.tz),
        "ok": all(c["state"] == "ok" for c in sources) and not monitors,
        "monitors_checked": len(s.gl.cfg.monitors),
        "sources": sources,
        "monitors": monitors,
    }
