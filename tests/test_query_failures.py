"""Queries Graylog cannot run as written, and field names that differ from the defaults."""

from __future__ import annotations

import pytest

from graylog_mcp import scan, tools
from graylog_mcp.client import GraylogError, QueryError
from graylog_mcp.operations import OPERATIONS
from graylog_mcp.recording import RecordContext, run_recorded
from graylog_mcp.trace import trace_request

WIDE = "deadlock OR timeout OR refused OR reset OR declined"


async def recorded(app, name, **kwargs):
    result, _ = await run_recorded(OPERATIONS[name], lambda: app, RecordContext(), kwargs)
    return result


# ----------------------------------------------------------------------------- too many clauses


async def test_search_with_too_many_bare_words_runs_on_the_message(make_app, version):
    app, fake = make_app(version)
    everything = await tools.search_logs(app, query=WIDE, range="2h")
    fake.max_bare_words = 3
    out = await recorded(app, "search_logs", query=WIDE, range="2h")
    assert out["total"] == everything["total"] == 31
    assert "message" in out["narrowed"]
    assert out["query"] == WIDE


@pytest.mark.parametrize(
    "name, args",
    [
        ("count_logs", {}),
        ("log_histogram", {}),
        ("top_values", {"field": "source"}),
        ("error_summary", {}),
    ],
)
async def test_counting_with_too_many_bare_words_runs_on_the_message(make_app, version, name, args):
    app, fake = make_app(version)
    before = await recorded(app, name, query=WIDE, range="2h", **args)
    assert "narrowed" not in before
    fake.max_bare_words = 3
    after = await recorded(app, name, query=WIDE, range="2h", **args)
    assert "message" in after.pop("narrowed")
    assert {k: v for k, v in after.items() if k != "range"} == {k: v for k, v in before.items() if k != "range"}


async def test_a_full_text_field_is_sampled_where_bare_words_expand_too_far(make_app, version):
    app, fake = make_app(version)
    fake.max_bare_words = 3
    out = await tools.top_values(app, "message", query=WIDE, range="2h")
    assert out["sampled"] == 31 and out["values"]


async def test_scan_rules_run_where_bare_words_expand_too_far(make_app):
    app, fake = make_app()
    fake.max_bare_words = 3
    out = await scan.scan(app, range="1h")
    skipped = [s for s in out.get("skipped", []) if "clauses" in s["skipped"]]
    assert skipped == []


async def test_too_many_clauses_says_what_to_write_when_it_cannot_be_narrowed(make_app, monkeypatch):
    app, fake = make_app()
    monkeypatch.setattr(type(fake), "_too_many_clauses", lambda self, query: True)
    with pytest.raises(GraylogError, match=r"too many clauses.*message:\(a OR b\)"):
        await tools.search_logs(app, query=WIDE, range="2h")


async def test_universal_search_that_hides_its_error_is_answered_by_views(make_app):
    """A 500 'Missing search type result!' says nothing about the query: it is not reported as bad syntax."""
    app, fake = make_app()
    real = fake.universal
    fake.universal = lambda qs: (real(qs), fake.json(500, {"message": "Missing search type result!"}))[1]
    out = await tools.search_logs(app, query="deadlock", range="2h")
    assert out["total"] == 6


async def test_a_syntax_error_is_still_explained(make_app, version):
    app, _ = make_app(version)
    with pytest.raises(QueryError, match="Cannot parse"):
        await tools.search_logs(app, query="(deadlock", range="2h")


# ----------------------------------------------------------------------------- leading wildcards


@pytest.mark.parametrize("name", ["search_logs", "count_logs", "log_histogram", "top_values"])
async def test_leading_wildcard_names_the_values_that_match(make_app, name):
    app, _ = make_app()
    args = {"field": "source"} if name == "top_values" else {}
    with pytest.raises(QueryError, match=r'service:\*ate\*.*"gateway"'):
        await OPERATIONS[name].fn(app, query="service:*ate* AND level:6", range="2h", **args)


async def test_leading_wildcard_values_are_redacted(make_app):
    app, _ = make_app()
    with pytest.raises(QueryError) as caught:
        await tools.search_logs(app, query="password:*unter*", range="2h")
    assert "hunter2" not in str(caught.value)


async def test_leading_wildcard_without_a_match_says_so(make_app):
    app, _ = make_app()
    with pytest.raises(QueryError, match=r"no value of service"):
        await tools.search_logs(app, query="service:*zzz*", range="2h")


# ----------------------------------------------------------------------------- streams and field names


async def test_every_tool_takes_all_streams(make_app):
    app, _ = make_app()
    out = await trace_request(app, "req-7f3a9c", streams=["*"])
    assert out["services"]


def _rename(fake, **names):
    for msg in fake.messages:
        for old, new in names.items():
            if old in msg:
                msg[new] = msg.pop(old)


async def test_errors_group_by_the_exception_field_these_logs_have(make_app, version):
    app, fake = make_app(version)
    _rename(fake, exception_class="exceptionClass", logger_name="loggerName")
    out = await tools.error_summary(app, range="2h")
    assert out["group_by"] == "exceptionClass"
    assert out["groups"][0]["value"] == "java.net.SocketTimeoutException"
    by_logger = await tools.error_summary(app, range="2h", group_by="logger")
    assert by_logger["group_by"] == "loggerName" and by_logger["groups"]
    compared = await tools.compare_periods(app, window="1h")
    assert compared["group_by"] == "exceptionClass" and compared["groups"]


async def test_scan_finds_new_error_types_under_another_field_name(make_app):
    app, fake = make_app()
    _rename(fake, exception_class="exceptionClass")
    out = await scan.scan(app, range="10m", rules=["new_error_types"])
    assert not out.get("skipped")


async def test_a_configured_group_field_is_never_replaced(make_app):
    app, fake = make_app(investigation={"group_fields": {"exception": "acme_error"}})
    _rename(fake, exception_class="exceptionClass")
    out = await tools.error_summary(app, range="2h")
    assert out["group_by"] == "acme_error"
    assert out["groups"] == []


# ----------------------------------------------------------------------------- fewer bytes


async def test_selected_fields_are_the_only_ones_asked_of_universal_search(make_app):
    app, fake = make_app()
    out = await tools.search_logs(app, query="deadlock", range="2h", fields=["message"], dedup_lines=False)
    asked = [r for r in fake.requests if "search/universal" in str(r.url)]
    assert asked[0].url.params["fields"] == "message,timestamp"
    assert out["messages"][0]["ref"].startswith("graylog_3/") and out["messages"][0]["ts"]


async def test_deep_paging_points_at_extract(make_app):
    app, _ = make_app()
    first = await tools.search_logs(app, range="2h", limit=5)
    assert "extract" not in first.get("hint", "")
    later = await tools.search_logs(app, range="2h", limit=5, offset=100)
    assert "kind='extract'" in later["hint"]
