"""One model tool for local operations setup and approval."""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from graylog_mcp.toolspecs.spec import Instance, ToolSpec, single


class ConfigureArgs(BaseModel):
    action: Literal["status", "check", "propose_operations", "propose_monitor", "approve", "reject", "undo"] = "status"
    instance: Instance = None
    sources: Annotated[
        list[dict[str, Any]] | None,
        Field(
            description="Complete replacement sources: name, kind, query, "
            "fields {operation, service?, method?, latency?, status?|ok?, code?, parent?, child?, parent_function?}, "
            "latency_unit=ms|s, normalize, failure? {class: Lucene query} for failures the status misses, "
            "e.g. {business: 'result:REJECTED'}, links? [{to: source it calls, by: route|trace, route only: "
            "from_field?, to_field?, service_from? + service_to?}]"
        ),
    ] = None
    operation: Annotated[str, Field(description="service + method + normalized operation")] = ""
    source: Annotated[str, Field(description="Approved source name; omitted only when unambiguous")] = ""
    rules: Annotated[
        list[str] | None, Field(description="Monitor rules: p95 > 1000ms, err > 2%, traffic < 50%, new error code")
    ] = None
    window: str = "10m"
    baseline: Literal["1d", "7d"] = "1d"
    evidence: Annotated[list[dict[str, Any]] | None, Field(description="Per-source coverage and redacted samples")] = (
        None
    )
    steps: Annotated[
        list[dict[str, Any]] | None,
        Field(description="Read-only calls that led here, up to 30: {tool, arguments, result}, one short line each"),
    ] = None
    id: str = ""
    range: str = "24h"


CONFIGURE = ToolSpec(
    "configure",
    "Configure operations",
    "Propose local operation sources/monitors; pending until approved. status shows active/pending/history; "
    "check tests approved ones against the logs. "
    "Local clients only. Call approve ONLY after explicit user approval. "
    "undo refuses if config changed since approval. A proposed source validates as ready, partial (no latency) "
    "or needs_extractor (operation only in message text); approving a proposal with the latter is refused. "
    "Monitor rules=[] proposes removal; window sustains breaches, baseline=1d|7d is seasonal. Never writes Graylog.",
    ConfigureArgs,
    single("configure"),
    read_only=False,
)
