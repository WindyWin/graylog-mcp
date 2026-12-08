import { useEffect, useState } from "preact/hooks";
import { api, errorText } from "../api";
import { currentPage, state } from "../store";
import { fmtMs } from "../explorer";
import { openLogs } from "../logs";
import {
    type MonitorProposal,
    type OperationAnswer,
    type OperationRow,
    type OperationSeries,
    type OperationStatus,
    WATCH_GLYPH,
    breachStart,
    errorTone,
    fmtRate,
    fmtSpan,
    functionBars,
    hottestFunction,
    monitorGroup,
    openMonitor,
    operationLogs,
    operationPick,
    p95Limit,
    p95Tone,
    pickOperation,
    pinState,
    requestsPerMinute,
    statusSegments,
    treeIndent,
} from "../operations";
import { Icon, Skeleton, num } from "./UI";
import { LatencyChart } from "./LatencyChart";
import { OperationPath } from "./OperationPath";
import { MethodText } from "./MethodText";

// Both answers of the page: the one operation (its figures and its buckets over time) and, once it is
// found, its functions
function useDetail(instance: string, refresh: number) {
    const pick = operationPick.value;
    const [series, setSeries] = useState<OperationSeries | null>(null),
        [functions, setFunctions] = useState<OperationAnswer | null>(null),
        [error, setError] = useState(""),
        [functionError, setFunctionError] = useState("");
    const active = () =>
        currentPage.value === "operations" && !!instance && !!state.value;
    useEffect(() => {
        setSeries(null);
        setError("");
        if (!active()) return;
        let live = true;
        const params = new URLSearchParams({
            instance,
            range: pick.range,
            series: "1",
            parent: pick.parent,
        });
        if (pick.service) params.set("service", pick.service);
        if (pick.method) params.set("method", pick.method);
        if (pick.source) params.set("source", pick.source);
        void api<OperationSeries>(`/api/explorer/operations?${params}`)
            .then((d) => live && setSeries(d))
            .catch((e) => live && setError(errorText(e)));
        return () => {
            live = false;
        };
    }, [
        currentPage.value,
        !!state.value,
        instance,
        pick.service,
        pick.parent,
        pick.method,
        pick.source,
        pick.range,
        refresh,
    ]);
    // An operation without a query is redacted: its route would match nothing
    const wanted = !!series?.operation?.query;
    useEffect(() => {
        setFunctions(null);
        setFunctionError("");
        if (!active() || !wanted) return;
        let live = true;
        const params = new URLSearchParams({
            instance,
            range: pick.range,
            level: "function",
            parent: pick.parent,
        });
        if (pick.service) params.set("service", pick.service);
        if (pick.method) params.set("method", pick.method);
        // The requests the functions are divided by come from the source the operation was found in
        if (series?.source) params.set("parent_source", series.source);
        void api<OperationAnswer>(`/api/explorer?${params}`)
            .then((d) => live && setFunctions(d))
            .catch((e) => live && setFunctionError(errorText(e)));
        return () => {
            live = false;
        };
    }, [
        series,
        wanted,
        currentPage.value,
        !!state.value,
        instance,
        pick.service,
        pick.parent,
        pick.method,
        pick.range,
    ]);
    return { series, functions, error, functionError };
}
function KeyValue({
    label,
    tone = "",
    children,
}: {
    label: string;
    tone?: string;
    children: string;
}) {
    return (
        <div>
            <dt>{label}</dt>
            <dd class={tone}>{children}</dd>
        </div>
    );
}
const SEGMENT_TITLE = { other: "no 2xx to 5xx status" } as Record<
    string,
    string
>;
// The mix of status classes of the window as one bar with its legend
function StatusMix({ row }: { row: OperationRow }) {
    const segments = statusSegments(row.status_mix);
    return (
        <>
            <div class="card-head op-mix-head">
                <h2>Status</h2>
                <span class="meta muted small">2xx · 3xx · 4xx · 5xx</span>
            </div>
            <div class="op-mix">
                <div
                    class="mix"
                    role="img"
                    aria-label={segments
                        .map((s) => `${s.key} ${s.share}`)
                        .join(", ")}
                >
                    {segments.map((s) => (
                        <i
                            key={s.key}
                            class={`s${s.key}`}
                            style={{ width: `${s.width}%` }}
                        />
                    ))}
                </div>
                <div class="legend">
                    {segments.map((s) => (
                        <span
                            key={s.key}
                            title={`${num(s.count)} requests${
                                SEGMENT_TITLE[s.key]
                                    ? ` with ${SEGMENT_TITLE[s.key]}`
                                    : ""
                            }`}
                        >
                            <i class={`s${s.key}`} />
                            {s.key} {s.share}
                        </span>
                    ))}
                </div>
            </div>
        </>
    );
}
// The most frequent codes one operation logged
function ErrorCodes({ row, range }: { row: OperationRow; range: string }) {
    const codes = row.error_codes ?? [];
    return (
        <div class="card op-codes">
            <div class="card-head">
                <h2>Error codes</h2>
                <span class="meta muted small">last {range}</span>
            </div>
            {codes.length ? (
                codes.map((c) => (
                    <div class="r" key={c.code}>
                        <span class="nm">
                            {c.code}
                            {Object.entries(c.classes ?? {}).map(
                                ([name, n]) => (
                                    <span
                                        class="badge"
                                        key={name}
                                        title={`${num(n)} ${name} failures`}
                                    >
                                        {name}
                                    </span>
                                ),
                            )}
                        </span>
                        <span class="muted">{num(c.count)}</span>
                    </div>
                ))
            ) : (
                <p class="inline-msg muted mono">none</p>
            )}
            {row.error_codes_more && (
                <p class="inline-msg">Showing the most frequent codes only.</p>
            )}
        </div>
    );
}
const ms = (value?: number | null) => (value == null ? "—" : fmtMs(value));
// Names the function that takes most of the operation's p95: the hot one nothing hot below it explains
function HotNote({ part }: { part: OperationAnswer["sources"][number] }) {
    const parentP95 = part.parent?.p95_ms,
        hot = hottestFunction(part.rows, parentP95);
    if (!hot) return null;
    const { row, share } = hot;
    return (
        <p class="inline-msg op-fn-note">
            <b>{row.function}</b> takes the most of the operation's p95:{" "}
            {ms(row.latency_ms?.p95)}
            {parentP95 != null &&
                ` of ${fmtMs(parentP95)}${share == null ? "" : ` (${share}%)`}`}
            .{row.caller && " Called from "}
            {row.caller && <b>{row.caller}</b>}
            {row.caller && "."}
        </p>
    );
}
// One operation: its figures, its monitor and where the time goes. Reads the address (operationPick).
export function OperationDetail({
    instance,
    status,
    proposals,
    refresh,
}: {
    instance: string;
    status: OperationStatus | undefined;
    proposals: MonitorProposal[];
    refresh: number;
}) {
    const pick = operationPick.value,
        range = pick.range;
    const { series, functions, error, functionError } = useDetail(
        instance,
        refresh,
    );
    if (error)
        return (
            <p role="alert" class="inline-msg bad-text">
                {error}
            </p>
        );
    if (!series) return <Skeleton />;
    const row = series.operation;
    if (!row)
        return (
            <div class="card">
                <p class="inline-msg">
                    Operation not found in the current window:{" "}
                    <span class="mono">
                        <MethodText text={pick.method} /> {pick.parent}
                    </span>
                    {pick.service && ` in ${pick.service}`}
                    {pick.source && ` (source ${pick.source})`}.{" "}
                    {series.note ??
                        `It may have had no traffic in the last ${range}, or its route or method may differ from the monitor key.`}
                </p>
                <div class="actions op-detail-actions">
                    <button
                        class="btn"
                        onClick={() =>
                            pickOperation({
                                parent: "",
                                method: "",
                                source: "",
                            })
                        }
                    >
                        {pick.service
                            ? `Back to ${pick.service}`
                            : `Back to ${instance}`}
                    </button>
                </div>
            </div>
        );
    const source = series.source;
    const pin = pinState(status?.monitors ?? [], proposals, row.key, source),
        monitor = status
            ? monitorGroup(status, row.key, source, Date.now() / 1000)
            : null;
    const parts = (functions?.sources ?? []).filter((p) => p.rows.length);
    return (
        <>
            <div class="card">
                <div class="card-head">
                    <h2 class="mono op-route">
                        <MethodText text={row.method || ""} /> {row.operation}
                    </h2>
                    <span class="spacer" />
                    <button
                        class="btn"
                        disabled={!row.query}
                        onClick={() =>
                            row.query &&
                            openLogs(operationLogs(row, instance, range))
                        }
                    >
                        Open in Logs
                    </button>
                    <button
                        class={`btn${pin.state === "off" ? " primary" : ""}`}
                        disabled={pin.state === "off" && !row.query}
                        onClick={() => openMonitor(instance, row.key, source)}
                    >
                        <Icon name="pin" />
                        {pin.state === "off" ? "Watch this" : "Edit monitor"}
                    </button>
                </div>
                <p class="op-detail-sub">
                    <span class="badge mono" title={series.kind}>
                        {source}
                    </span>
                    <span>{row.service}</span>
                    {monitor && (
                        <span class={`op-state ${monitor.group}`}>
                            <span class="g" aria-hidden="true">
                                {WATCH_GLYPH[monitor.group]}
                            </span>
                            {monitor.label}
                        </span>
                    )}
                </p>
                <dl class="op-strip">
                    <KeyValue label="req/min">
                        {fmtRate(requestsPerMinute(row.count, range))}
                    </KeyValue>
                    <KeyValue label="err %" tone={errorTone(row.error_pct)}>
                        {row.error_pct == null ? "—" : String(row.error_pct)}
                    </KeyValue>
                    <KeyValue label="p50">{ms(row.latency_ms?.p50)}</KeyValue>
                    <KeyValue label="p95" tone={p95Tone(row.latency_ms?.p95)}>
                        {ms(row.latency_ms?.p95)}
                    </KeyValue>
                    <KeyValue label="p99">{ms(row.latency_ms?.p99)}</KeyValue>
                </dl>
            </div>
            {row.query && (
                <OperationPath
                    instance={instance}
                    source={source}
                    refresh={refresh}
                />
            )}
            <div class="dgrid op-dgrid">
                <div>
                    {(series.buckets.length > 0 || row.status_mix) && (
                        <div class="card">
                            {series.buckets.length > 0 && (
                                <>
                                    <div class="card-head">
                                        <h2>Latency and traffic</h2>
                                        <span class="meta muted small">
                                            last {range} ·{" "}
                                            {fmtSpan(series.interval_s)} buckets
                                        </span>
                                    </div>
                                    <LatencyChart
                                        series={series}
                                        range={range}
                                        limit={
                                            monitor
                                                ? p95Limit(monitor.monitor)
                                                : null
                                        }
                                        breachFrom={
                                            monitor?.group === "breaching"
                                                ? (breachStart(monitor.state) ??
                                                  series.buckets[
                                                      series.buckets.length - 1
                                                  ].t)
                                                : null
                                        }
                                    />
                                </>
                            )}
                            {row.status_mix && <StatusMix row={row} />}
                        </div>
                    )}
                </div>
                <div>
                    {!row.query && (
                        <p class="inline-msg">
                            Functions are unavailable for this operation.
                        </p>
                    )}
                    {functionError && (
                        <p role="alert" class="inline-msg bad-text">
                            Could not read the functions: {functionError}
                        </p>
                    )}
                    {parts.map((part) => (
                        <div class="card" key={part.source}>
                            <div class="card-head">
                                <h2>Where the time goes</h2>
                                {parts.length > 1 && (
                                    <span class="badge mono">
                                        {part.source}
                                    </span>
                                )}
                                <span class="meta muted small">
                                    functions · p95 · total time in {range} ·
                                    calls per request
                                </span>
                            </div>
                            {part.note && <p class="inline-msg">{part.note}</p>}
                            <div class="op-fnhead">
                                <span>Function</span>
                                <span>p95</span>
                                <span>Total</span>
                                <span>Calls</span>
                            </div>
                            {functionBars(part.rows).map(
                                ({ row: fn, width, depth, calls, hot }, i) => (
                                    <div
                                        class="op-fn"
                                        key={i}
                                        title={`${num(fn.count)} requests${
                                            fn.error_pct
                                                ? ` · ${fn.error_pct}% errors`
                                                : ""
                                        }`}
                                    >
                                        <span
                                            class="nm"
                                            style={{
                                                paddingLeft: `${treeIndent(depth)}px`,
                                            }}
                                        >
                                            {depth > 0 && (
                                                <span
                                                    class="op-tree"
                                                    aria-hidden="true"
                                                >
                                                    └
                                                </span>
                                            )}
                                            {fn.query ? (
                                                <button
                                                    title="Open its lines in Logs"
                                                    onClick={() =>
                                                        openLogs(
                                                            operationLogs(
                                                                fn,
                                                                instance,
                                                                range,
                                                                fn.function,
                                                            ),
                                                        )
                                                    }
                                                >
                                                    {fn.function}
                                                </button>
                                            ) : (
                                                fn.function
                                            )}
                                        </span>
                                        <span
                                            class={`v${hot ? " hot" : ""}`}
                                            title={
                                                hot
                                                    ? "Half or more of the operation's p95"
                                                    : undefined
                                            }
                                        >
                                            {ms(fn.latency_ms?.p95)}
                                        </span>
                                        <span class="v">{ms(fn.sum_ms)}</span>
                                        <span class="v">{calls}</span>
                                        <span class="bar">
                                            <i
                                                class={hot ? "hot" : ""}
                                                style={{ width: `${width}%` }}
                                            />
                                        </span>
                                    </div>
                                ),
                            )}
                            <HotNote part={part} />
                            {part.more && (
                                <p class="inline-msg">
                                    Showing only the first functions. Narrow the
                                    window to see more.
                                </p>
                            )}
                        </div>
                    ))}
                    {row.error_codes && <ErrorCodes row={row} range={range} />}
                </div>
            </div>
        </>
    );
}
