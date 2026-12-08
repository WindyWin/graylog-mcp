import { useEffect, useState } from "preact/hooks";
import { api, errorText } from "../api";
import { fmtMs } from "../explorer";
import { openTrace } from "../explorer-store";
import { currentPage, state } from "../store";
import {
    type PathAnswer,
    type PathPart,
    classHeading,
    errorTone,
    operationPick,
    p95Tone,
    pathHeading,
    pickOperation,
} from "../operations";
import { num } from "./UI";
import { MethodText } from "./MethodText";

function Hop({ part, row }: { part: PathPart; row: PathPart["rows"][number] }) {
    const classes = Object.entries(row.error_pct_by_class ?? {}).filter(
        ([, pct]) => pct,
    );
    const p95 = row.latency_ms?.p95;
    return (
        <div class="op-hop">
            <button
                class="op-link"
                disabled={!row.query}
                title="Open this operation"
                onClick={() =>
                    pickOperation({
                        service: row.service,
                        method: row.method,
                        parent: row.operation,
                        source: part.source,
                    })
                }
            >
                {row.service} <MethodText text={row.method || ""} />{" "}
                {row.operation}
            </button>
            <span class="v">
                {row.calls_per_request != null
                    ? `${row.calls_per_request}× per request`
                    : `${num(row.count)} req`}
            </span>
            {row.error_pct != null && (
                <span class={`v ${errorTone(row.error_pct)}`}>
                    err {row.error_pct}%
                </span>
            )}
            {classes.map(([name, pct]) => (
                <span class="v" key={name}>
                    {classHeading(name)} {pct}%
                </span>
            ))}
            {p95 != null && (
                <span class={`v ${p95Tone(p95)}`}>p95 {fmtMs(p95)}</span>
            )}
        </div>
    );
}
function Part({ part }: { part: PathPart }) {
    const { lead, source, how } = pathHeading(part);
    return (
        <>
            <div class="op-path-head">
                <span>{lead}</span>
                <b>{source}</b>
                <span>· {how}</span>
            </div>
            {part.rows.map((row) => (
                <Hop key={row.key} part={part} row={row} />
            ))}
            {!part.rows.length && !part.note && (
                <p class="inline-msg">Nothing matched in this window.</p>
            )}
            {part.more && (
                <p class="inline-msg">Showing the busiest operations only.</p>
            )}
            {part.note && <p class="inline-msg">{part.note}</p>}
        </>
    );
}
// The operations linked to the one in the address, and one failed request to follow. Shown only when there is
// something to show: a source without links and without a traceable failure has no path.
export function OperationPath({
    instance,
    source,
    refresh,
}: {
    instance: string;
    source: string;
    refresh: number;
}) {
    const pick = operationPick.value;
    const [path, setPath] = useState<PathAnswer | null>(null),
        [error, setError] = useState("");
    useEffect(() => {
        setPath(null);
        setError("");
        if (currentPage.value !== "operations" || !state.value) return;
        let live = true;
        const params = new URLSearchParams({
            instance,
            range: pick.range,
            links: "1",
            parent: pick.parent,
            source,
        });
        if (pick.service) params.set("service", pick.service);
        if (pick.method) params.set("method", pick.method);
        void api<PathAnswer>(`/api/explorer/operations?${params}`)
            .then((d) => live && setPath(d))
            .catch((e) => live && setError(errorText(e)));
        return () => {
            live = false;
        };
    }, [
        currentPage.value,
        !!state.value,
        instance,
        source,
        pick.service,
        pick.parent,
        pick.method,
        pick.range,
        refresh,
    ]);
    if (error)
        return (
            <p role="alert" class="inline-msg bad-text">
                Could not read the path: {error}
            </p>
        );
    if (!path || (!path.links.length && !path.failed_trace)) return null;
    const upstream = path.links.filter((p) => p.direction === "upstream"),
        downstream = path.links.filter((p) => p.direction === "downstream");
    const failed = path.failed_trace;
    return (
        <div class="card">
            <div class="card-head">
                <h2>Path</h2>
                <span class="spacer" />
                {failed && (
                    <button
                        class="btn sm"
                        title={`Trace ${failed}`}
                        onClick={() =>
                            void openTrace(instance, failed, path.range)
                        }
                    >
                        Trace the latest failed request
                    </button>
                )}
            </div>
            {upstream.map((part) => (
                <Part key={`up ${part.source} ${part.by}`} part={part} />
            ))}
            {path.links.length > 0 && (
                <div class="op-here">
                    ▸ {pick.service} <MethodText text={pick.method} />{" "}
                    {pick.parent}
                </div>
            )}
            {downstream.map((part) => (
                <Part key={`down ${part.source} ${part.by}`} part={part} />
            ))}
            {path.note && <p class="inline-msg">{path.note}</p>}
        </div>
    );
}
