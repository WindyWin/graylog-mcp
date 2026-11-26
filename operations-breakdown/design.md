# Operations breakdown and watchlist: design

Prototype: `ui-demo/admin/operations-demo.html` (open it in a browser; the demo switches are in the status bar).
Status: proposal, 26 November 2026. Nothing is built.

## Problem

The admin page breaks an environment down to services. Below that, the Logs → Dashboard API table
(`explorer.py` `_endpoints`) picks one field per kind from fixed lists (`endpoint_fields`, `latency_fields`,
`status_fields`). That assumes every log line has the same shape.

Real environments don't work that way. The facts about one request are spread over several log types, each with its
own field names:

| Log type | What it gives |
|---|---|
| Gateway | service, method, full URL, status, duration |
| In-service interceptor | path, `Class->method`, execution time, success flag |
| Workflow publisher | workflow and step, but only in the message text |

None of the default names matched on the environment we looked at. The API table was empty there, and so was any
latency.

## What we want

1. Out of the box nothing is configured, and the breakdown stops at services, as today.
2. **The agent sets an environment up.** It explores with the existing read-only tools and proposes *operation
   sources*. The proposal waits as **pending** until the user approves it, in chat or on the admin page. Approved
   changes can be undone. Editing by hand is a fallback.
3. The breakdown then goes env → service → operation (API, consumer) → function. Each level comes from its own source.
4. A **watchlist** holds monitors on operations:
   - p95 above a limit
   - error % above a limit
   - traffic below a share of the baseline
   - a new error code

   Each rule has a "for N minutes" window and a seasonal baseline. The agent can propose monitors too, and they go
   through the same approval. The local server checks approved monitors, and they are visible to the agent through
   `scan`.

Graylog stays read-only throughout. Only the local config and the local state change.

## Concepts

- **Operation source.** A named entry made of:
  - a Lucene `query` that selects one log type
  - a field per role: `service`, `operation`, `method`, `latency` (+ unit), `status` or `ok`, and an optional `child`
    for functions
  - `normalize` for routes
- **Operation.** One value of a source's operation field after normalization, e.g. `POST /api/v1/orders/{id}/pay`.
  It is keyed by `service + method + operation`.
- **Monitor.** An operation key, rules, a `for` window and a baseline (`1d` or `7d`, the same as `scan`
  `baseline_shift`).
- **Proposal.** A pending change to the sources or monitors, with its author (the agent in a client session, the
  `detect` CLI, or the admin page), its time and the evidence the author gave.

## Config shape

```toml
[[instances."acme/prod".workloads]]
name = "API · gateway"
kind = "api"                       # api | consumer | function | workflow
query = 'log_type:"gateway"'
fields.service = "backend"
fields.operation = "url"
fields.method = "method"
fields.latency = "duration_ms"
latency_unit = "ms"
fields.status = "status_code"
normalize = true                   # host, query string, ids, uuids → {id}, {uuid}

[[instances."acme/prod".workloads]]
name = "Function"
kind = "function"
query = 'log_type:"interceptor" AND _exists_:report_name'
fields.operation = "report_name"
fields.parent = "servlet_uri"      # joins to the in-service API
fields.latency = "execution_time"

[[instances."acme/prod".monitors]]
operation = "orders-api POST /api/v1/orders/{id}/pay"
rules = ["p95 > 1000ms", "err > 2%"]
for = "10m"
baseline = "1d"
```

Pending proposals do not go in `config.toml`. They live in a small local store next to `contexts.db`. Approval
writes the config through `setup/tomlwrite.py` and keeps the previous version so it can be undone.

## Agent surface

- **One new tool, `configure`**, so the model surface stays small.
  - `action='propose_operations'` takes an instance, a list of sources, and per source the evidence it found
    (coverage and samples).
  - `action='propose_monitor'` takes an operation key, rules, a window and a baseline.
  - `action='status'` lists what is active and what is pending.
- **The tool validates before saving.** Each source's query must match messages, and its fields must exist. Latency
  must be numeric. The result shows the normalized route preview.
- **Writes are local only.** Like the `investigation` tool, it is not annotated read-only. It writes local state,
  never Graylog.
- **Nothing it proposes takes effect until approved.**
  - The user can approve on the admin page.
  - Or the agent can call `configure action='approve' id=…`, but only after the user says yes in chat. The tool's
    description says so, and the client's permission prompt is a second check.
- **A skill, `graylog-setup`, guides the exploration.** It covers which `describe`/`aggregate`/`search_logs` calls
  to make, and how to recognise a gateway log, an interceptor log and a consumer log.
- **`graylog-mcp detect --operations`** runs the same heuristics without a model and saves the same kind of proposal.

## Backend reuse

- **Per-source breakdown.** Extract `explorer._endpoints` into a function that takes a source instead of a `Scope`.
  - It runs a terms aggregation on the operation field, with count, `max(timestamp)` and percentiles of the latency
    field, plus a second round with `any_of` for errors and slow counts.
- **Normalization.**
  1. Fetch the top raw values (top × 5).
  2. Group them by template in Python.
  3. For exact percentiles, run the second round once per template, with a query that ORs that template's raw values.
     Cap it at the top N templates.
- **Function level.** A terms aggregation on `child`, filtered to one parent operation, with sum and p95 of latency.
- **Monitor checks.**
  - Build `scan` `checks` from the monitors. `scan` already does exact counts, baselines (`baseline_shift`),
    `per_traffic` and `new_groups`.
  - The admin server runs them every 5 minutes, sharing the existing per-instance gate (`explorer.gate`), and stores
    the state locally.
  - `scan` called by the model includes the monitors as a rule group named `monitors`.
- **Overview.** A monitors card and the needs-attention rows read the stored states.

## Decisions (confirmed 26 November 2026)

1. **Naming.** The UI says "Operations". Code and config say `workloads`, because `operations.py` already means "an
   MCP operation". In the config that is `[[instances.<key>.workloads]]`.
2. **Notifications are later work.** This version shows breaches on the page and through `scan` only.
3. **Approval.** Proposals from the agent or from `detect` stay pending until the user approves them, in chat or on
   the page. Undo is kept.
4. **Workflow steps** need a Graylog-side extractor or pipeline. We point to it and never write it.

## Order of work

1. **Quick win, a separate small PR.** Extend `detect` and the default lists with camelCase names:
   `statusCodeRaw`, `executeDuration`, `loggerName`, `exceptionClass`.
2. **Sources.** The config schema and parsing, a per-source breakdown in `explorer.py`, normalization, and a
   `/api/explorer` level parameter. Tests use `tests/fake_graylog.py` with two log types.
3. **Proposals.** The local store, the `configure` tool (propose, status, approve), the admin Operation sources page
   (approve, reject, undo, history), and `detect --operations`.
4. **UI.** The breakdown drill-down to operation and function in `ui/` (Logs dashboard or a new Breakdown page, to be
   decided against the prototype).
5. **Monitors.** The schema, the checker loop, the Watchlist page and dialog, the Overview card, and the `scan`
   integration.
6. **Docs.** README, CHANGELOG and the skill.
