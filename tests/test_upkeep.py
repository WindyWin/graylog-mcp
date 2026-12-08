"""Changing approved operation sources: what must survive a new proposal, and the check that they still fit."""

from __future__ import annotations

import pytest

from graylog_mcp import configuration
from graylog_mcp.client import GraylogError
from graylog_mcp.tools import ToolInputError
from tests.test_links import GATEWAY, ORDERS, TRACE, make_app, traffic

KEY = "orders-api POST /orders/{id}/pay"
SECRET = 'result:"REJECTED" AND NOT owner:"support@acme.test"'


def approved(app):
    return app.gl("main").cfg.workloads


async def propose(app, sources):
    return await configuration.configure(
        app, action="propose_operations", sources=sources, evidence=[{} for _ in sources]
    )


async def change(app, sources):
    proposal = await propose(app, sources)
    await configuration.configure(app, action="approve", id=proposal["id"])
    return proposal


async def watch(app, rules):
    proposal = await configuration.configure(
        app, action="propose_monitor", operation=KEY, source="gateway", rules=rules
    )
    await configuration.configure(app, action="approve", id=proposal["id"])


def owned(version: str):
    fake = traffic(version)
    for message in fake.messages:
        message["owner"], message["token"] = "support@acme.test", "expired"
    return fake


async def test_masked_values_read_from_status_and_sent_back_keep_what_they_hid(tmp_path, monkeypatch):
    failure = {"business": SECRET, "auth": 'token:"expired"'}
    app = make_app(tmp_path, monkeypatch, owned("5.2.4"), [{**ORDERS, "failure": failure}])
    shown = (await configuration.configure(app, action="status"))["workloads"]
    assert "support@acme.test" not in str(shown) and "expired" not in str(shown)

    # A change beside the masked values, and the source renamed: both queries come back whole.
    proposal = await change(app, [{**shown[0], "name": "renamed", "latency_unit": "s"}])
    assert approved(app)[0].failure == failure
    assert "support@acme.test" not in str(proposal)


async def test_a_mark_that_stands_for_nothing_approved_is_refused(tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch, owned("5.2.4"), [{**ORDERS, "failure": {"business": SECRET}}])
    before = (tmp_path / "config.toml").read_text()
    edited = {**ORDERS, "failure": {"business": 'result:"FRAUD" AND NOT owner:"[EMAIL]"'}}
    with pytest.raises(ToolInputError, match=r"failure\.business holds a masked value"):
        await propose(app, [edited])
    assert (tmp_path / "config.toml").read_text() == before


async def test_an_error_about_a_restored_query_does_not_quote_it(tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch, owned("5.2.4"), [{**ORDERS, "failure": {"business": SECRET}}])
    shown = (await configuration.configure(app, action="status"))["workloads"]
    with pytest.raises(ToolInputError) as refused:
        await propose(app, [{**shown[0], "fields": {**shown[0]["fields"], "latency": "gone"}}])
    assert "'gone' is absent" in str(refused.value) and "support@" not in str(refused.value)


@pytest.mark.parametrize(
    ("sources", "why"),
    [
        ([{**GATEWAY, "name": "edge"}], "source 'gateway' is gone"),
        ([], "source 'gateway' is gone"),
        (
            [{**GATEWAY, "fields": {k: v for k, v in GATEWAY["fields"].items() if k != "method"}}],
            "maps service or method differently",
        ),
        ([{**GATEWAY, "normalize": False}], "normalize is turned off"),
        (
            [{**GATEWAY, "fields": {k: v for k, v in GATEWAY["fields"].items() if k != "status"}}],
            "no status or ok field",
        ),
    ],
)
async def test_sources_that_would_stop_a_monitor_are_refused(tmp_path, monkeypatch, sources, why):
    app = make_app(tmp_path, monkeypatch, traffic("5.2.4"), [GATEWAY])
    await watch(app, ["err > 2%"])
    with pytest.raises(ToolInputError, match=why) as refused:
        await propose(app, sources)
    assert KEY in str(refused.value)


async def test_a_change_that_keeps_the_monitor_working_goes_through(tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch, traffic("5.2.4"), [GATEWAY])
    await watch(app, ["err > 2%"])
    await change(app, [{**GATEWAY, "failure": {"business": 'code:"418"'}}, ORDERS])
    assert [w.name for w in approved(app)] == ["gateway", "orders"]


async def test_an_unchanged_source_that_stopped_logging_does_not_block_a_change_to_another(tmp_path, monkeypatch):
    stale = {**ORDERS, "name": "legacy", "query": 'log_type:"gone"'}
    app = make_app(tmp_path, monkeypatch, traffic("5.2.4"), [GATEWAY, stale])
    proposal = await change(app, [{**GATEWAY, "latency_unit": "s"}, stale])
    kept = proposal["evidence"]["validation"][1]
    assert kept["status"] == "unverified" and "matched no messages" in kept["note"]
    assert [w.name for w in approved(app)] == ["gateway", "legacy"]
    # Changed, it must validate again.
    with pytest.raises(ToolInputError, match="matched no messages"):
        await propose(app, [GATEWAY, {**stale, "latency_unit": "s"}])


async def test_a_search_that_fails_for_an_unchanged_source_does_not_block_the_proposal(tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch, traffic("5.2.4"), [GATEWAY, ORDERS])
    validate = configuration.validate_source

    async def slow(s, w):
        if w.name == "orders":
            raise GraylogError("the search timed out")
        return await validate(s, w)

    monkeypatch.setattr(configuration, "validate_source", slow)
    proposal = await change(app, [{**GATEWAY, "latency_unit": "s"}, ORDERS])
    kept = proposal["evidence"]["validation"][1]
    assert kept["status"] == "unverified" and "timed out" in kept["note"]


async def test_status_offers_undo_only_for_the_approval_that_left_the_config_as_it_is(tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch, traffic("5.2.4"), [GATEWAY])
    first = await change(app, [{**GATEWAY, "latency_unit": "s"}])
    second = await change(app, [GATEWAY, ORDERS])
    undoable = {p["id"]: p["undoable"] for p in configuration.status(app)["proposals"]}
    assert undoable == {first["id"]: False, second["id"]: True}
    configuration.decide(app, "main", second["id"], "undo")
    undoable = {p["id"]: p["undoable"] for p in configuration.status(app)["proposals"]}
    assert undoable == {first["id"]: True, second["id"]: False}


async def test_a_link_broken_by_changing_its_target_is_not_carried_over(tmp_path, monkeypatch):
    linked = {**GATEWAY, "links": [{"to": "orders", "by": "route", "to_field": "request_uri"}]}
    app = make_app(tmp_path, monkeypatch, traffic("5.2.4"), [linked, ORDERS])
    elsewhere = {**ORDERS, "query": 'log_type:"billing"', "fields": {"operation": "action"}, "failure": {}}
    with pytest.raises(ToolInputError, match="'request_uri' is absent"):
        await propose(app, [linked, elsewhere])


@pytest.mark.parametrize("version", ["4.3.0", "5.2.4", "7.0.0"])
async def test_check_says_ok_while_the_settings_fit(tmp_path, monkeypatch, version):
    app = make_app(
        tmp_path, monkeypatch, traffic(version), [{**GATEWAY, "links": [{"to": "orders", "by": "route"}]}, ORDERS]
    )
    await watch(app, ["err > 2%"])
    result = await configuration.configure(app, action="check")
    assert result["ok"] is True and result["monitors_checked"] == 1 and result["monitors"] == []
    assert [(c["name"], c["state"], c["messages"]) for c in result["sources"]] == [
        ("gateway", "ok", 4),
        ("orders", "ok", 6),
    ]


async def test_check_says_what_no_longer_fits_the_logs(tmp_path, monkeypatch):
    fake = traffic("5.2.4")
    coded = {**GATEWAY, "fields": {**GATEWAY["fields"], "code": "error_code"}}
    legacy = {**ORDERS, "name": "legacy", "query": 'log_type:"gone"'}
    linked = {**ORDERS, "links": [TRACE]}
    billing = {"name": "billing", "kind": "api", "query": 'log_type:"billing"', "fields": {"operation": "action"}}
    for message in fake.messages:
        if message.get("log_type") == "gateway":
            message["error_code"] = "ORDER_LOCKED"
    app = make_app(tmp_path, monkeypatch, fake, [coded, linked, legacy, billing])
    await watch(app, ["p95 > 1s"])
    # The service renames its latency field, no request is rejected any more and the ids stop being passed on.
    for message in fake.messages:
        if message.get("log_type") == "in-service":
            message["took_ms"] = message.pop("took")
            message["result"] = "OK"
        if message.get("log_type") == "billing":
            message["trace_id"] = "fake-trace-unrelated"

    result = await configuration.configure(app, action="check")
    assert result["ok"] is False
    gateway, orders, gone, charged = result["sources"]
    assert gateway["state"] == "ok"
    # A code on requests no failure rule counts: where a new business failure shows first.
    assert gateway["uncounted_codes"] == [{"value": "ORDER_LOCKED", "requests": 3}]
    assert orders["state"] == "broken"
    assert orders["problems"] == ["latency field 'took' is on none of its messages"]
    assert "failure.business matched nothing in this window" in orders["warnings"]
    assert "link to 'billing': none of 4 sampled trace ids found there" in orders["warnings"]
    assert (gone["state"], gone["problems"]) == ("broken", ["the query matches no messages"])
    assert charged["state"] == "ok"
    assert result["monitors"] == []


async def test_check_lists_a_monitor_without_traffic(tmp_path, monkeypatch):
    fake = traffic("5.2.4")
    app = make_app(tmp_path, monkeypatch, fake, [GATEWAY])
    await watch(app, ["err > 2%"])
    for message in fake.messages:
        if message.get("log_type") == "gateway":
            message["url"] = "/baskets/1/pay"
    result = await configuration.configure(app, action="check")
    assert result["ok"] is False
    assert result["monitors"] == [
        {"operation": KEY, "source": "gateway", "warning": "no requests of this operation in this window"}
    ]


async def test_check_changes_nothing_and_redacts_what_it_quotes(tmp_path, monkeypatch):
    fake = owned("5.2.4")
    app = make_app(tmp_path, monkeypatch, fake, [{**ORDERS, "fields": {**ORDERS["fields"], "code": "owner"}}])
    before = (tmp_path / "config.toml").read_text()
    result = await configuration.configure(app, action="check")
    assert result["sources"][0]["uncounted_codes"][0]["value"] == "[EMAIL]"
    assert "support@" not in str(result)
    assert (tmp_path / "config.toml").read_text() == before
