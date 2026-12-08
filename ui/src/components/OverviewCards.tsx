import { useEffect, useState } from "preact/hooks";
import type { ComponentChildren } from "preact";
import { api, errorText } from "../api";
import { currentEnv, currentPage, instances, navigate, state } from "../store";
import { fmtMs } from "../explorer";
import {
    type OperationAnswer,
    type OperationLine,
    type OperationStatus,
    errorTone,
    fmtErrorPct,
    loadOperationStatus,
    fmtRequests,
    monitorOverview,
    monitorOverviewText,
    mostErrorOperations,
    operationInstance,
    operationLines,
    operationName,
    operationStatuses,
    operationsRefresh,
    p95Tone,
    repeatedNames,
    showOperation,
    slowestOperations,
} from "../operations";
import { plural } from "./UI";
import { MethodText } from "./MethodText";

// The three cards the Operations feature adds to the overview: monitors, and the slowest and the most failing
// operations of the environment in view over the last hour
const WINDOW = "1h";
function OperationList({
    instance,
    lines,
    all,
    empty,
    value,
}: {
    instance: string;
    lines: OperationLine[];
    all: OperationLine[];
    empty: string;
    value: (line: OperationLine) => { text: string; tone: string };
}) {
    if (!lines.length) return <p class="muted small">{empty}</p>;
    // Over every operation read, not only the listed ones: a twin outside the top four still needs telling apart
    const repeated = repeatedNames(all);
    return (
        <div class="ov-lines">
            {lines.map((line) => {
                const { text, tone } = value(line);
                return (
                    <div
                        class="ov-line"
                        key={`${line.source}\n${line.row.key}`}
                    >
                        <button
                            class="op-link mono"
                            title={`Open this operation, read from ${line.source}`}
                            onClick={() =>
                                showOperation(instance, {
                                    service: line.row.service,
                                    method: line.row.method || "",
                                    operation: line.row.operation,
                                    source: line.source,
                                })
                            }
                        >
                            <MethodText text={operationName(line)} />
                        </button>
                        {repeated.has(operationName(line)) && (
                            <span class="badge mono">{line.source}</span>
                        )}
                        <span class="ov-count mono muted">
                            {fmtRequests(line.row.count)}
                        </span>
                        <span class={`ov-value mono ${tone}`}>{text}</span>
                    </div>
                );
            })}
        </div>
    );
}
function OperationCard({
    title,
    instance,
    error,
    loading,
    children,
}: {
    title: string;
    instance: string;
    error: string;
    loading: boolean;
    children: ComponentChildren;
}) {
    return (
        <section class="card ov-card">
            <div class="card-head">
                <h2>{title}</h2>
                <span class="spacer" />
                <span class="muted small">{instance}, last hour</span>
            </div>
            {error ? (
                <p role="alert" class="inline-msg">
                    Could not read operations: {error}
                </p>
            ) : loading ? (
                <p class="muted small">Loading…</p>
            ) : (
                children
            )}
        </section>
    );
}
export function OverviewCards() {
    const [error, setError] = useState(""),
        [answer, setAnswer] = useState<OperationAnswer | null>(null),
        [answerError, setAnswerError] = useState("");
    const envs = instances.value.filter(
            (e) => !currentEnv.value || e.name === currentEnv.value,
        ),
        names = envs.map((e) => e.name).join("|"),
        instance = operationInstance(),
        data = envs
            .map((e) => operationStatuses.value[e.name])
            .filter((d): d is OperationStatus => !!d),
        own = operationStatuses.value[instance],
        hasSources = !!own?.workloads.length;
    useEffect(() => {
        if (currentPage.value !== "home" || !state.value) return;
        let live = true;
        const load = () => {
            setError("");
            void Promise.all(
                envs.map((e) => loadOperationStatus(e.name)),
            ).catch((e) => {
                if (live) setError(errorText(e));
            });
        };
        load();
        const timer = setInterval(load, 60_000);
        return () => {
            live = false;
            clearInterval(timer);
        };
    }, [currentPage.value, names, !!state.value, operationsRefresh.value]);
    // The answer stays while it reloads; it is dropped only for another environment
    useEffect(() => {
        setAnswer(null);
        setAnswerError("");
    }, [instance, hasSources]);
    // One request serves both lists; the same 60 s refresh as the monitors
    useEffect(() => {
        if (currentPage.value !== "home" || !state.value || !hasSources) return;
        let live = true;
        const load = () =>
            void api<OperationAnswer>(
                `/api/explorer?${new URLSearchParams({ instance, range: WINDOW, level: "operation" })}`,
            )
                .then((d) => {
                    if (!live) return;
                    setAnswer(d);
                    setAnswerError("");
                })
                .catch((e) => {
                    if (live) setAnswerError(errorText(e));
                });
        load();
        const timer = setInterval(load, 60_000);
        return () => {
            live = false;
            clearInterval(timer);
        };
    }, [
        currentPage.value,
        !!state.value,
        instance,
        hasSources,
        operationsRefresh.value,
    ]);
    const sources = data.some((d) => d.workloads.length),
        monitors = monitorOverview(data, Date.now() / 1000),
        watched = data.reduce((n, d) => n + d.monitors.length, 0),
        pending = data.reduce(
            (n, d) =>
                n + d.proposals.filter((p) => p.status === "pending").length,
            0,
        ),
        lines = operationLines(answer),
        loading = !answer && !answerError;
    return (
        <div class="ov-grid">
            <section class="card ov-card">
                <div class="card-head">
                    <h2>Monitors</h2>
                    <span class="muted small">
                        {currentEnv.value || "all environments"}
                    </span>
                    <span class="spacer" />
                    <button
                        class="btn sm"
                        onClick={() => navigate("watchlist")}
                    >
                        Watchlist
                    </button>
                </div>
                {error ? (
                    <p role="alert" class="inline-msg">
                        Could not read monitors: {error}
                    </p>
                ) : !data.length ? (
                    <p class="muted small">Loading…</p>
                ) : !sources ? (
                    <>
                        <div class="ov-big muted">—</div>
                        <p class="muted small">
                            No operation sources yet. Ask your agent to propose
                            them, then approve them on the Operation sources
                            page.
                        </p>
                        <button class="btn" onClick={() => navigate("sources")}>
                            Set up sources
                        </button>
                    </>
                ) : !watched ? (
                    <>
                        <div class="ov-big muted">—</div>
                        <p class="muted small">
                            No monitors yet.{" "}
                            {monitors.proposed
                                ? `${plural(monitors.proposed, "proposed monitor", "proposed monitors")} waiting for review.`
                                : "Ask your agent to propose some, then approve them on the Watchlist."}
                        </p>
                    </>
                ) : (
                    <>
                        <div class="ov-big">
                            <span class={monitors.breaching ? "bad" : ""}>
                                {monitors.breaching}
                            </span>{" "}
                            <span class="muted">breaching</span>
                        </div>
                        <p class="muted small mono">
                            {monitorOverviewText(monitors)}
                        </p>
                    </>
                )}
                {!!pending && (
                    <button class="btn sm" onClick={() => navigate("sources")}>
                        Review proposals
                    </button>
                )}
            </section>
            {!hasSources && !!own && sources && (
                <p class="muted small ov-note">
                    No operation sources in {instance}, so its slowest and most
                    failing operations are not listed.
                </p>
            )}
            {hasSources && (
                <>
                    <OperationCard
                        title="Slowest operations · p95"
                        instance={instance}
                        error={answerError}
                        loading={loading}
                    >
                        <OperationList
                            instance={instance}
                            lines={slowestOperations(lines)}
                            all={lines}
                            empty="No operation reports a latency in this window."
                            value={({ row }) => ({
                                text: fmtMs(row.latency_ms!.p95!),
                                tone: p95Tone(row.latency_ms!.p95),
                            })}
                        />
                    </OperationCard>
                    <OperationCard
                        title="Most errors · err %"
                        instance={instance}
                        error={answerError}
                        loading={loading}
                    >
                        <OperationList
                            instance={instance}
                            lines={mostErrorOperations(lines)}
                            all={lines}
                            empty="No operation had errors in this window."
                            value={({ row }) => ({
                                text: fmtErrorPct(row.error_pct!),
                                tone: errorTone(row.error_pct),
                            })}
                        />
                    </OperationCard>
                </>
            )}
        </div>
    );
}
