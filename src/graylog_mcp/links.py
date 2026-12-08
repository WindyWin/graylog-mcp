"""The path of one operation through the sources that link to each other (``links`` of a source): the operations that
call it and the ones it calls, each with its own figures and failure classes, and one failed request to follow."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from graylog_mcp.backends.base import COUNT, MessageQuery
from graylog_mcp.client import GraylogError
from graylog_mcp.config import Link, Workload
from graylog_mcp.explorer import Scope, any_of, gate, open_scope
from graylog_mcp.tools import App, ToolInputError, and_queries, escape_field, phrase
from graylog_mcp.workloads import MAX_RAW, _operation_query, errors, normalize_route, source_breakdown

MAX_HOPS = 5  # operations listed per linked source
MAX_PARTS = 4  # links read for one operation, upstream and downstream together
MAX_VALUES = 20  # raw route or service values read to join on a field other than the operation's own
MAX_ROUTES = 3  # route templates those values may add up to
MAX_TRACES = 50  # requests a trace link follows
TRACE_LINES = 200  # lines read, newest first, to find them


async def _route_clause(
    s: Scope,
    here: Workload,
    query: str,
    parent: str,
    service: str,
    here_field: str,
    here_service: str,
    there_field: str,
    there_service: str,
) -> tuple[str | None, str | None]:
    """The clause selecting, in the other source, the lines joined by route to the operation ``query`` selects here,
    or ``None`` and why. Costs one search when a joining field is not the operation's own route or service."""
    from graylog_mcp.monitors import route_filter  # monitors imports configuration, which validates links

    operation = here.fields["operation"]
    here_field = here_field or operation
    named = [f for f in (here_field, here_service, there_field, there_service) if f]
    if any(s.app.redactor.is_sensitive_field(f) for f in named):
        return None, "The link joins on a redacted field, so it is not followed."
    known = {operation: parent}
    if service and (field := here.fields.get("service")):
        known[field] = service
    wanted = [f for f in dict.fromkeys((here_field, here_service)) if f and f not in known]
    found = {f: [v] for f, v in known.items()}
    if wanted:
        agg = await s.aggregate(query, wanted, MAX_VALUES + 1, [COUNT])
        if agg.sampled is not None:
            return None, f"{' and '.join(wanted)} must support exact terms aggregations to join by route."
        rows, _ = agg.split_missing()
        if not rows:
            return None, f"No request of this operation carries {' and '.join(wanted)}."
        for i, f in enumerate(wanted):
            found[f] = list(dict.fromkeys(str(r.keys[i]) for r in rows[:MAX_VALUES]))
    # The operation's own route is already as its source writes it; a value read from another field may carry ids.
    routes = found[here_field] if here_field == operation else [normalize_route(v) for v in found[here_field]]
    routes = list(dict.fromkeys(routes))
    matched = [route_filter(there_field, r, True) for r in routes[:MAX_ROUTES]]
    clause = matched[0] if len(matched) == 1 else " OR ".join(f"({c})" for c in matched)
    if here_service:
        clause = and_queries(clause, any_of(there_service, found[here_service]))
    note = None
    if len(routes) > MAX_ROUTES:
        note = f"{here_field} holds {len(routes)} routes; only the {MAX_ROUTES} most frequent are joined."
    return clause, note


def _usable(s: Scope, value: Any, field: str) -> bool:
    return isinstance(value, str | int) and str(value) != "" and s.redact(field, value) == value


async def _traced(s: Scope, query: str, names: list[str], limit: int) -> list[tuple[str, str]]:
    """Distinct trace ids of the lines ``query`` selects, newest first, each with the field that held it."""
    present = " OR ".join(f"_exists_:{escape_field(f)}" for f in names)
    page = await s.gl.search(
        MessageQuery(
            query=and_queries(query, present),
            timerange=s.tr,
            streams=s.streams,
            limit=limit,
            fields=("timestamp", *names),
        )
    )
    ids: dict[str, str] = {}
    for message in page.messages:
        field = next((f for f in names if _usable(s, message.fields.get(f), f)), None)
        if field:
            ids.setdefault(str(message.fields[field]), field)
    return list(ids.items())


async def _trace_names(s: Scope) -> list[str]:
    known = {f["name"] for f in await s.gl.fields()}
    return [f for f in s.gl.cfg.trace_fields if f in known and not s.app.redactor.is_sensitive_field(f)]


async def validate_links(s: Scope, source: Workload, by_name: dict[str, Workload]) -> list[dict[str, Any]]:
    """Check each link of a proposed source on a sample: the fields a route link names must exist, and how many of
    the busiest routes (or of the recent trace ids) are found in the other source. Nothing matching is reported, not
    refused: the other layer may simply have had no traffic."""
    from graylog_mcp.monitors import route_filter

    out = []
    for link in source.links:
        other = by_name[link.to]
        found: dict[str, Any] = {"to": link.to, "by": link.by, "sampled": 0, "matched": 0}
        out.append(found)
        if link.by == "trace":
            names = await _trace_names(s)
            ids = (
                [v for v, _ in await _traced(s, and_queries(s.query, source.query), names, TRACE_LINES)][:MAX_TRACES]
                if names
                else []
            )
            found["sampled"] = len(ids)
            if ids:
                shared = and_queries(s.query, other.query, " OR ".join(any_of(f, ids) for f in names))
                seen: set[str] = set()
                for name in names:
                    agg = await s.aggregate(shared, [name], MAX_TRACES + 1, [COUNT])
                    seen |= {str(r.keys[0]) for r in agg.split_missing()[0]}
                found["matched"] = len(seen & set(ids))
            continue
        here_field = link.from_field or source.fields["operation"]
        there_field = link.to_field or other.fields["operation"]
        for field, w in (
            (here_field, source),
            (there_field, other),
            (link.service_from, source),
            (link.service_to, other),
        ):
            if field and not await s.gl.count(
                and_queries(s.query, w.query, f"_exists_:{escape_field(field)}"), s.tr, s.streams
            ):
                raise ToolInputError(
                    f"{source.name}: link to {link.to!r}: field {field!r} is absent from the messages of {w.name!r}"
                )
        agg = await s.aggregate(and_queries(s.query, source.query), [here_field], MAX_VALUES, [COUNT])
        routes = [str(r.keys[0]) for r in agg.split_missing()[0]]
        if here_field != source.fields["operation"] or source.normalize:
            routes = [normalize_route(v) for v in routes]
        routes = list(dict.fromkeys(routes))[:MAX_HOPS]
        found["sampled"] = len(routes)
        for route in routes:
            clause = and_queries(s.query, other.query, route_filter(there_field, route, True))
            found["matched"] += bool(await s.gl.count(clause, s.tr, s.streams))
    return out


async def _hops(s: Scope, other: Workload, clause: str) -> dict[str, Any]:
    joined = replace(other, query=and_queries(other.query, clause))
    part = await source_breakdown(s, joined, MAX_HOPS, slow=False, raw_cap=MAX_RAW)
    rows = [{k: v for k, v in row.items() if k != "raw_values"} for row in part["rows"]]
    capped = part.get("raw_values_capped", False)
    out = {"rows": rows, "more": part.get("more", False) and not capped}
    if capped:
        out["note"] = f"The figures cover the {MAX_RAW} most frequent raw values only."
    return out


async def operation_links(
    app: App,
    instance: str | None = None,
    query: str | None = None,
    streams: str | None = None,
    range: str | None = "1h",
    from_time: str | None = None,
    to_time: str | None = None,
    parent: str | None = None,
    source: str | None = None,
    service: str | None = None,
    method: str | None = None,
) -> dict[str, Any]:
    """The operations linked to one operation (its route ``parent`` in ``source``, with service and method when the
    source has them), at most ``MAX_PARTS`` links: ``upstream`` ones from the sources that link here, ``downstream``
    ones from this source's own links, at most ``MAX_HOPS`` operations each with their count, errors and latency.

    A route link counts every line of the other source that joins (one search to read the joining values when they are
    not the operation's own, then the searches of a breakdown). A trace link follows at most ``MAX_TRACES`` recent
    requests of the operation, so its figures are a sample (``sampled_traces``). ``failed_trace`` is the trace id of
    the newest failed request that has one."""
    if not parent or not source:
        raise ToolInputError("links require parent (the operation's route) and source")
    s = await open_scope(app, instance, query, streams, range, from_time, to_time)
    by_name = {w.name: w for w in s.gl.cfg.workloads}
    chosen = by_name.get(source)
    if chosen is None or chosen.kind == "function":
        raise ToolInputError(f"unknown operation source {source!r}")
    edges: list[tuple[str, Link, Workload]] = [
        ("upstream", link, w) for w in s.gl.cfg.workloads for link in w.links if link.to == chosen.name
    ]
    edges += [("downstream", link, by_name[link.to]) for link in chosen.links]
    out: dict[str, Any] = {**s.header(), "source": chosen.name, "links": [], "failed_trace": None, "note": None}
    selected, out["note"] = _operation_query(s, chosen, parent, service or "", method or "")
    if selected is None:
        return app.redactor.value(out)
    if len(edges) > MAX_PARTS:
        out["note"] = f"{len(edges)} links join this source; the first {MAX_PARTS} are shown."
    async with gate(s.gl):
        names = await _trace_names(s)
        traces: list[tuple[str, str]] | None = None
        for direction, link, other in edges[:MAX_PARTS]:
            part: dict[str, Any] = {
                "direction": direction,
                "by": link.by,
                "source": other.name,
                "kind": other.kind,
                "rows": [],
                "more": False,
                "note": None,
            }
            out["links"].append(part)
            try:
                clause: str | None
                if link.by == "trace":
                    if traces is None:
                        traces = (await _traced(s, selected, names, TRACE_LINES))[:MAX_TRACES] if names else []
                    part["sampled_traces"] = len(traces)
                    if not traces:
                        part["note"] = (
                            f"No request of this operation carries a trace id ({', '.join(s.gl.cfg.trace_fields)}), "
                            "so it cannot be followed by trace."
                        )
                        continue
                    ids = [value for value, _ in traces]
                    clause = " OR ".join(any_of(f, ids) for f in names)
                else:
                    up = direction == "upstream"
                    mine = (link.to_field, link.service_to) if up else (link.from_field, link.service_from)
                    theirs = (link.from_field, link.service_from) if up else (link.to_field, link.service_to)
                    clause, part["note"] = await _route_clause(
                        s,
                        chosen,
                        selected,
                        parent,
                        service or "",
                        *mine,
                        theirs[0] or other.fields["operation"],
                        theirs[1],
                    )
                    if clause is None:
                        continue
                    if method and "method" in chosen.fields and (field := other.fields.get("method")):
                        clause = and_queries(clause, f"{escape_field(field)}:{phrase(method)}")
                hops = await _hops(s, other, clause)
                hops["note"] = " ".join(filter(None, (part["note"], hops.get("note")))) or None
                part.update(hops)
            except (GraylogError, ToolInputError) as exc:  # one link that cannot be read leaves the others
                part["note"] = f"Could not be read: {str(exc)[:200]}"
                continue
            if link.by == "trace" and direction == "downstream":
                for row in part["rows"]:
                    row["calls_per_request"] = round(row["count"] / part["sampled_traces"], 2)
        failed = errors(chosen)
        if names and failed:
            try:
                found = await _traced(s, and_queries(selected, failed), names, 1)
            except GraylogError:  # the path is still worth showing without it
                found = []
            if found:
                out["failed_trace"] = found[0][0]
    return app.redactor.value(out)
