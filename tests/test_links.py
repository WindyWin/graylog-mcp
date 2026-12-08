"""Links between operation sources: the path of one operation, joined by route and by trace id."""

from __future__ import annotations

import pytest

from graylog_mcp import configuration, links
from graylog_mcp.config import ConfigError, parse_workloads, workload_dict
from graylog_mcp.setup import configfile
from graylog_mcp.tools import App, ToolInputError
from tests.fake_graylog import FakeGraylog
from tests.test_regressions import _add

GATEWAY = {
    "name": "gateway",
    "kind": "api",
    "query": 'log_type:"gateway"',
    "normalize": True,
    "fields": {"service": "backend", "operation": "url", "method": "method", "latency": "took", "status": "code"},
}
ORDERS = {
    "name": "orders",
    "kind": "api",
    "query": 'log_type:"in-service"',
    "normalize": True,
    "fields": {
        "service": "application",
        "operation": "request_uri",
        "method": "verb",
        "latency": "took",
        "ok": "success",
    },
    "failure": {"business": 'result:"REJECTED"'},
}
BILLING = {
    "name": "billing",
    "kind": "api",
    "query": 'log_type:"billing"',
    "fields": {"service": "application", "operation": "action", "latency": "took", "ok": "success"},
}
ROUTE = {"to": "orders", "by": "route", "service_from": "backend", "service_to": "application"}
TRACE = {"to": "billing", "by": "trace"}


def traffic(version: str) -> FakeGraylog:
    """Four paid orders (one rejected, one failed) through a gateway that logs no trace id, then the order service
    and, for three of them, the billing service, which do."""
    fake = FakeGraylog(version)
    fake.messages = []
    for i in range(4):
        url = f"/orders/{10 + i}/pay"
        _add(fake, seconds_ago=100 + i, log_type="gateway", backend="orders-api", url=url, method="POST",
             took=300 + i, code=503 if i == 3 else 200)  # fmt: skip
        _add(fake, seconds_ago=99 + i, log_type="in-service", application="orders-api", request_uri=url, verb="POST",
             took=200 + i, success=i != 3, result="REJECTED" if i == 0 else "OK",
             trace_id=f"fake-trace-{i}")  # fmt: skip
        if i < 3:
            _add(fake, seconds_ago=98 + i, log_type="billing", application="billing-api", action="charge",
                 took=50 + i, success=i != 1, trace_id=f"fake-trace-{i}")  # fmt: skip
    # Another service with the same route, and another method: neither is on this path.
    _add(fake, seconds_ago=50, log_type="in-service", application="shop-api", request_uri="/orders/1/pay",
         verb="POST", took=10, success=True)  # fmt: skip
    _add(fake, seconds_ago=50, log_type="in-service", application="orders-api", request_uri="/orders/1/pay",
         verb="GET", took=10, success=True)  # fmt: skip
    # A charge no order asked for.
    _add(fake, seconds_ago=40, log_type="billing", application="billing-api", action="charge", took=9,
         success=True, trace_id="fake-trace-other")  # fmt: skip
    return fake


def make_app(tmp_path, monkeypatch, fake: FakeGraylog, sources: list[dict]) -> App:
    monkeypatch.setenv("FAKE_GRAYLOG_TOKEN", "fake-token")
    path = tmp_path / "config.toml"
    data = {
        "instances": {"main": {"url": "https://graylog.test", "token_env": "FAKE_GRAYLOG_TOKEN", "workloads": sources}}
    }
    configfile.save(path, data)
    return App.create(configfile.validate(data, source=str(path)), transport=fake.transport)


PATH = [{**GATEWAY, "links": [ROUTE]}, {**ORDERS, "links": [TRACE]}, BILLING]


@pytest.mark.parametrize("version", ["4.3.0", "5.2.4", "7.0.0"])
async def test_a_gateway_operation_shows_the_service_operation_it_calls_by_route(tmp_path, monkeypatch, version):
    app = make_app(tmp_path, monkeypatch, traffic(version), PATH)
    answer = await links.operation_links(
        app, parent="/orders/{id}/pay", source="gateway", service="orders-api", method="POST"
    )

    [down] = answer["links"]
    assert (down["direction"], down["by"], down["source"], down["note"]) == ("downstream", "route", "orders", None)
    [row] = down["rows"]
    assert (row["service"], row["method"], row["operation"], row["count"]) == (
        "orders-api",
        "POST",
        "/orders/{id}/pay",
        4,
    )
    assert row["errors_by_class"] == {"technical": 1, "business": 1}
    assert row["error_pct"] == 50
    # The gateway logs no trace id, so there is no failed request to follow from here.
    assert answer["failed_trace"] is None


@pytest.mark.parametrize("version", ["4.3.0", "5.2.4", "7.0.0"])
async def test_the_service_operation_shows_its_caller_and_the_calls_a_trace_follows(tmp_path, monkeypatch, version):
    app = make_app(tmp_path, monkeypatch, traffic(version), PATH)
    answer = await links.operation_links(
        app, parent="/orders/{id}/pay", source="orders", service="orders-api", method="POST"
    )

    up, down = answer["links"]
    assert (up["direction"], up["source"]) == ("upstream", "gateway")
    assert [(r["operation"], r["count"]) for r in up["rows"]] == [("/orders/{id}/pay", 4)]
    assert (down["direction"], down["by"], down["source"], down["sampled_traces"]) == (
        "downstream",
        "trace",
        "billing",
        4,
    )
    [charge] = down["rows"]
    assert (charge["operation"], charge["count"], charge["calls_per_request"]) == ("charge", 3, 0.75)
    assert charge["errors"] == 1
    # The newest failed request of the operation: the rejected one.
    assert answer["failed_trace"] == "fake-trace-0"


async def test_a_hop_counts_every_raw_route_behind_its_template(tmp_path, monkeypatch):
    fake = traffic("5.2.4")
    # Forty orders, forty raw routes: more than a breakdown of five operations would read by default.
    for i in range(40):
        _add(fake, seconds_ago=200 + i, log_type="in-service", application="orders-api",
             request_uri=f"/orders/{500 + i}/pay", verb="POST", took=5, success=True)  # fmt: skip
    app = make_app(tmp_path, monkeypatch, fake, PATH)

    answer = await links.operation_links(
        app, parent="/orders/{id}/pay", source="gateway", service="orders-api", method="POST"
    )
    [down] = answer["links"]
    assert [r["count"] for r in down["rows"]] == [44]
    assert (down["more"], down["note"]) == (False, None)


async def test_a_route_link_can_read_the_route_from_another_field(tmp_path, monkeypatch):
    fake = traffic("5.2.4")
    for message in fake.messages:
        if message.get("log_type") == "gateway":
            message["upstream_path"] = "/internal" + message["url"]
        elif message.get("log_type") == "in-service":
            message["request_uri"] = "/internal" + message["request_uri"]
    link = {**ROUTE, "from_field": "upstream_path"}
    app = make_app(tmp_path, monkeypatch, fake, [{**GATEWAY, "links": [link]}, ORDERS])

    answer = await links.operation_links(
        app, parent="/orders/{id}/pay", source="gateway", service="orders-api", method="POST"
    )
    [row] = answer["links"][0]["rows"]
    assert (row["operation"], row["count"]) == ("/internal/orders/{id}/pay", 4)

    back = await links.operation_links(
        app, parent="/internal/orders/{id}/pay", source="orders", service="orders-api", method="POST"
    )
    assert [(r["operation"], r["count"]) for r in back["links"][0]["rows"]] == [("/orders/{id}/pay", 4)]


async def test_a_trace_link_says_when_nothing_can_be_followed(tmp_path, monkeypatch):
    app = make_app(
        tmp_path, monkeypatch, traffic("5.2.4"), [{**GATEWAY, "links": [{"to": "orders", "by": "trace"}]}, ORDERS]
    )
    answer = await links.operation_links(
        app, parent="/orders/{id}/pay", source="gateway", service="orders-api", method="POST"
    )

    [down] = answer["links"]
    assert down["rows"] == []
    assert down["sampled_traces"] == 0
    assert "carries a trace id" in down["note"]


async def test_a_route_link_naming_a_field_that_is_not_logged_is_refused(tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch, traffic("5.2.4"), [])
    link = {"to": "orders", "by": "route", "from_field": "upstream_path"}
    with pytest.raises(ToolInputError, match="'upstream_path' is absent from the messages of 'gateway'"):
        await configuration.configure(
            app, action="propose_operations", sources=[{**GATEWAY, "links": [link]}, ORDERS], evidence=[{}, {}]
        )


async def test_links_need_a_known_operation_source(tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch, traffic("5.2.4"), PATH)
    with pytest.raises(ToolInputError, match="unknown operation source"):
        await links.operation_links(app, parent="/orders", source="nothing")
    with pytest.raises(ToolInputError, match="links require parent"):
        await links.operation_links(app, source="gateway")


@pytest.mark.parametrize(
    ("link", "message"),
    [
        ({"to": "nothing", "by": "route"}, "not another source"),
        ({"to": "gateway", "by": "route"}, "not another source"),
        ({"to": "orders", "by": "guess"}, "expected route or trace"),
        ({"to": "orders", "by": "trace", "from_field": "url"}, "belong to a route link"),
        ({"to": "orders", "by": "route", "service_from": "backend"}, "go together"),
        ({"by": "route"}, "name the source"),
        ({"to": "orders", "by": "route", "extra": "x"}, "extra"),
    ],
)
def test_a_link_that_cannot_work_is_refused(link, message):
    with pytest.raises(ConfigError, match=message):
        parse_workloads([{**GATEWAY, "links": [link]}, ORDERS])


def test_links_keep_their_written_shape_and_older_sources_their_hash():
    gateway, orders = parse_workloads([{**GATEWAY, "links": [ROUTE]}, ORDERS])
    assert workload_dict(gateway)["links"] == [ROUTE]
    assert "links" not in workload_dict(orders)
    again = parse_workloads([workload_dict(gateway), workload_dict(orders)])
    assert again == (gateway, orders)


async def test_a_proposal_with_links_is_written_to_the_config_file_and_read_back(tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch, traffic("5.2.4"), [])
    proposed = await configuration.configure(app, action="propose_operations", sources=PATH, evidence=[{}, {}, {}])
    gateway, orders, billing = proposed["evidence"]["validation"]
    # The one route of the gateway is found in the order service; three of its four traces reached billing.
    assert gateway["link_matches"] == [{"to": "orders", "by": "route", "sampled": 1, "matched": 1}]
    assert orders["link_matches"] == [{"to": "billing", "by": "trace", "sampled": 4, "matched": 3}]
    assert "link_matches" not in billing
    await configuration.configure(app, action="approve", id=proposed["id"])

    written = (tmp_path / "config.toml").read_text()
    assert 'by = "trace"' in written
    loaded = configfile.load_raw(tmp_path / "config.toml")
    assert loaded["instances"]["main"]["workloads"][0]["links"] == [ROUTE]
