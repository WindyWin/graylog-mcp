"""aggregate kind='extract': values read out of the log text."""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta

import pytest

from graylog_mcp.config import ConfigError
from graylog_mcp.extract import Pattern, extract_values, route
from graylog_mcp.tools import ToolInputError
from graylog_mcp.toolspecs.search import AGGREGATE
from graylog_mcp.toolspecs.spec import resolve
from tests.conftest import make_config

# ----------------------------------------------------------------------------- patterns


@pytest.mark.parametrize(
    "pattern, text, found",
    [
        ('"elapsed":<ms>', '{"path":"/a","elapsed":57}', {"ms": "57"}),
        ("took=<ms>ms", "done took=12ms ok", {"ms": "12"}),
        ("<verb> <path> <code> in", "GET /api/o 200 in 5ms", {"verb": "GET", "path": "/api/o", "code": "200"}),
        ('"path":<p>', '{"path":"/a b","x":1}', {"p": "/a b"}),
        ("user=<u>", "user=bob, next", {"u": "bob"}),
        ("a <_> c <x>", "a b c d", {"x": "d"}),
        (r"\<id>=<x>", "<id>=7", {"x": "7"}),
        ("took=<ms>ms", "took=\n took=8ms", {"ms": "8"}),
        ("missing=<x>", "nothing here", None),
        ("took=<ms>ms", "took=12s", None),
        ("x=<x>", "x=", None),
    ],
)  # fmt: skip
def test_pattern(pattern, text, found):
    assert Pattern.parse(pattern).find(text) == found


@pytest.mark.parametrize("bad", ["", "no capture", "<a><b>", "x=<_>", "a=<x> b=<x>"])
def test_a_pattern_that_cannot_work_is_refused(bad):
    with pytest.raises(ToolInputError):
        Pattern.parse(bad)


def test_matching_does_not_backtrack():
    """The pattern comes from the model and runs in a server many sessions share."""
    pattern = Pattern.parse("a<x>a<y>a<z>b")
    started = time.monotonic()
    assert pattern.find("a" * 200_000) is None
    assert time.monotonic() - started < 1


@pytest.mark.parametrize(
    "value, template",
    [
        ("/orders/123/items", "/orders/{id}/items"),
        ("https://shop.test/orders/123?page=2", "https://shop.test/orders/{id}"),
        ("/o/0b9c5a1e-3a77-4d2f-9f41-5f0c0a1b2c3d", "/o/{id}"),
        ("/api/v2/orders", "/api/v2/orders"),
        ("GET", "GET"),
    ],
)
def test_route(value, template):
    assert route(value) == template


# ----------------------------------------------------------------------------- the operation


async def test_numbers_in_the_text_are_measured(make_app, version):
    app, _ = make_app(version)
    out = await extract_values(app, ["GET <path> <status> in <ms>ms"], query="service:gateway", range="3h")
    ms = out["values"]["ms"]
    assert out["read"] == 122 and out.get("total", 122) == 122 and out["matched"] == 120
    # 120 values cycling through 10..16
    assert (ms["count"], ms["min"], ms["p50"], ms["p95"], ms["max"]) == (120, 10, 13, 16, 16)
    assert out["values"]["path"]["top"] == [{"value": "/api/orders/{id}", "count": 120}]
    assert "note" not in out


async def test_groups_by_a_capture_and_sorts_by_p95(make_app):
    app, fake = make_app()
    for i, msg in enumerate(m for m in fake.messages if m["message"].startswith("GET ")):
        name, took = ("slow", 900 + i % 3) if i % 10 == 0 else ("fast", 5)
        msg["message"] = f"call={name} took={took}ms"
    args = {"query": "service:gateway", "range": "3h", "group_by": "call"}
    out = await extract_values(app, ["call=<call> took=<ms>ms"], **args)
    assert [g["value"] for g in out["groups"]] == ["fast", "slow"]
    slow = await extract_values(app, ["call=<call> took=<ms>ms"], sort="p95", **args)
    assert slow["groups"][0]["value"] == "slow"
    assert slow["groups"][0]["ms"]["p95"] >= 900 and slow["groups"][0]["count"] == 12


async def test_groups_by_a_field_of_the_message(make_app):
    app, _ = make_app()
    out = await extract_values(app, ["in <ms>ms"], query="service:gateway", range="3h", group_by="source")
    assert {g["value"] for g in out["groups"]} == {"web-1", "web-2"}


async def test_several_patterns_match_in_any_order(make_app):
    app, fake = make_app()
    for msg in fake.messages:
        if msg["message"].startswith("GET "):
            msg["message"] = '{"took":12,"path":"/api/orders/7"}'
    out = await extract_values(
        app, ['"path":<path>', '"took":<ms>'], query="service:gateway", range="3h", group_by="path"
    )
    assert out["groups"][0]["value"] == "/api/orders/{id}" and out["groups"][0]["ms"]["p50"] == 12


async def test_durations_in_different_units_become_milliseconds(make_app):
    app, fake = make_app()
    for i, msg in enumerate(m for m in fake.messages if m["message"].startswith("GET ")):
        msg["message"] = "took=1.5s" if i % 2 else "took=500ms"
    out = await extract_values(app, ["took=<t>"], query="service:gateway", range="3h")
    assert out["values"]["t"]["unit"] == "ms"
    assert (out["values"]["t"]["min"], out["values"]["t"]["max"]) == (500, 1500)


async def test_text_is_redacted_before_values_are_read(make_app):
    app, _ = make_app()
    out = await extract_values(app, ["token=<t>"], query="token", range="3h")
    assert "sk_live" not in json.dumps(out)
    card = await extract_values(app, ["card <a> "], query="charging", range="3h")
    assert "4111" not in json.dumps(card)


async def test_a_sensitive_group_field_is_masked(make_app):
    app, _ = make_app()
    out = await extract_values(app, ["after <ms>ms"], query="timeout", range="1h", group_by="password")
    assert "hunter2" not in json.dumps(out)
    assert out["groups"][0]["value"] == "[REDACTED]"


async def test_more_lines_than_the_cap_are_said_to_be_a_sample(make_app, version):
    app, _ = make_app(version, limits={"max_extract_lines": 50})
    out = await extract_values(app, ["in <ms>ms"], query="service:gateway", range="3h")
    assert out["read"] == 50 and out["total"] == 122
    assert "newest 50 of 122" in out["note"]


async def test_pages_are_read_whole_and_once(make_app, monkeypatch):
    monkeypatch.setattr("graylog_mcp.extract.PAGE", 25)
    app, fake = make_app()
    out = await extract_values(app, ["in <ms>ms"], query="service:gateway", range="3h")
    assert out["read"] == 122 and out["matched"] == 121
    assert len([r for r in fake.requests if "search/universal" in str(r.url)]) == 5


async def test_nothing_matched_shows_a_line_to_fix_the_pattern_with(make_app):
    app, _ = make_app()
    out = await extract_values(app, ["duration=<ms>"], query="token", range="3h")
    assert out["matched"] == 0 and out["values"] == {}
    assert "calling bank api" in out["unmatched_line"] and "sk_live" not in out["unmatched_line"]
    assert "pattern" in out["hint"]


async def test_nothing_found_says_so(make_app):
    app, _ = make_app()
    out = await extract_values(app, ["x=<x>"], query="zzznothing", range="3h")
    assert out["total"] == 0 and "no messages" in out["hint"]


async def test_bad_arguments_are_refused(make_app):
    app, _ = make_app()
    with pytest.raises(ToolInputError, match="sort"):
        await extract_values(app, ["x=<x>"], sort="p42")
    with pytest.raises(ToolInputError, match="patterns"):
        await extract_values(app, [])
    with pytest.raises(ToolInputError, match="same name"):
        await extract_values(app, ["x=<x>", "y=<x>"])


async def test_the_answer_stays_within_the_budget(make_app):
    app, fake = make_app(limits={"max_output_chars": 2000})
    for i, msg in enumerate(fake.messages):
        msg["message"] = f"call={'n' * 60}{i}x took={i}ms"
    out = await extract_values(app, ["call=<call> took=<ms>ms"], range="3h", group_by="call", limit=100)
    assert out["truncated"] and len(json.dumps(out)) <= 2000


async def test_the_tool_routes_extract():
    op, refused, args = resolve(AGGREGATE, {"kind": "extract", "patterns": ["x=<x>"], "group_by": "x"})
    assert op.name == "extract_values" and refused is None and args["group_by"] == "x"
    _, refused, _ = resolve(AGGREGATE, {"kind": "extract", "patterns": None})
    assert "patterns" in refused
    _, refused, _ = resolve(AGGREGATE, {"kind": "count", "patterns": ["x=<x>"]})
    assert "does not take patterns" in refused


def test_the_cap_cannot_pass_what_graylog_returns():
    with pytest.raises(ConfigError, match="max_extract_lines"):
        make_config(limits={"max_extract_lines": 10001})


async def test_the_scripting_api_reports_no_total_and_is_paged_to_the_end(make_app, monkeypatch):
    monkeypatch.setattr("graylog_mcp.extract.PAGE", 25)
    app, fake = make_app("5.2.4")
    fake.forbidden.update({"search/universal/absolute", "views/search/sync"})
    out = await extract_values(app, ["in <ms>ms"], query="service:gateway", range="3h")
    assert out["read"] == 122 and out["matched"] == 121 and "note" not in out


async def test_the_start_of_the_lines_read_is_named_when_sampled(make_app):
    app, fake = make_app(limits={"max_extract_lines": 10})
    out = await extract_values(app, ["in <ms>ms"], query="http_status:200", range="3h")
    oldest = datetime.fromisoformat(out["read_from"])
    assert timedelta(minutes=8) < fake.now - oldest < timedelta(minutes=11)
