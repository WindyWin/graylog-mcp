import { useState } from "preact/hooks";
import {
    type OperationSeries,
    fmtLatency,
    axisPattern,
    nearestPoint,
    stepPoint,
    seriesChart,
} from "../operations";

// A time in the browser's zone, in one of axisPattern's forms or with seconds ("HH:mm:ss")
function formatTime(t: number, pattern: string) {
    const at = new Date(t);
    const time = at.toLocaleTimeString("en-GB", {
        hour: "2-digit",
        minute: "2-digit",
        second: pattern.endsWith("ss") ? "2-digit" : undefined,
    });
    return pattern.startsWith("D")
        ? `${at.getDate()} ${at.toLocaleString("en-US", { month: "short" })} ${time}`
        : time;
}

const SWATCH = {
    p50: "var(--chart-mid)",
    p95: "var(--chart-ink)",
    p99: "var(--chart-warn)",
};
// Latency (p50, p95, p99) and traffic of one operation over the window. `limit` is the monitor's p95 limit
// in ms and `breachFrom` the epoch ms from which the monitor says it is breached; both may be null.
export function LatencyChart({
    series,
    range,
    limit,
    breachFrom,
}: {
    series: OperationSeries;
    range: string;
    limit: number | null;
    breachFrom: number | null;
}) {
    const [hover, setHover] = useState<number | null>(null);
    const chart = seriesChart(series.buckets, {
        intervalS: series.interval_s,
        limit,
        breachFrom,
        label: (t) =>
            formatTime(t, axisPattern(series.buckets, series.interval_s)),
    });
    const { width, height, barsHeight } = chart;
    const at = (e: PointerEvent) => {
        const box = (e.currentTarget as SVGElement).getBoundingClientRect();
        setHover(
            nearestPoint(chart, ((e.clientX - box.left) / box.width) * width)
                ?.bucket.t ?? null,
        );
    };
    const step = (e: KeyboardEvent) => {
        const to = stepPoint(chart, hover, e.key);
        if (!to) return;
        e.preventDefault();
        setHover(to.bucket.t);
    };
    const point = chart.points.find((p) => p.bucket.t === hover);
    const shown = point?.bucket;
    const hasLatency = chart.lines.length > 0;
    return (
        <div class="op-chart">
            {hasLatency ? (
                <svg
                    class="chart"
                    viewBox={`0 0 ${width} ${height}`}
                    role="img"
                    aria-label={`Latency p50, p95 and p99 over the last ${range}. Arrow keys read each bucket.`}
                    tabIndex={0}
                    onKeyDown={step}
                    onPointerMove={at}
                    onPointerLeave={() => setHover(null)}
                >
                    {chart.yTicks.map((tick) => (
                        <g key={tick.label}>
                            <line
                                class="grid"
                                x1={44}
                                x2={width - 12}
                                y1={tick.y}
                                y2={tick.y}
                            />
                            <text
                                class="axis"
                                x={38}
                                y={tick.y + 4}
                                text-anchor="end"
                            >
                                {tick.label}
                            </text>
                        </g>
                    ))}
                    {chart.band && (
                        <rect
                            class="brz"
                            x={chart.band.x}
                            y={12}
                            width={chart.band.width}
                            height={height - 12 - 24}
                        />
                    )}
                    {chart.limit && (
                        <>
                            <line
                                class="thr"
                                x1={44}
                                x2={width - 12}
                                y1={chart.limit.y}
                                y2={chart.limit.y}
                            />
                            <text class="thrt" x={48} y={chart.limit.y - 5}>
                                {chart.limit.label}
                            </text>
                        </>
                    )}
                    {chart.lines.map((line) => (
                        <path
                            key={line.key}
                            class={`l${line.key.slice(1)}`}
                            d={line.d}
                        />
                    ))}
                    {point && (
                        <line
                            class="cross"
                            x1={point.x}
                            x2={point.x}
                            y1={12}
                            y2={height - 24}
                        />
                    )}
                    {chart.xTicks.map((tick, i) => (
                        <text
                            key={i}
                            class="axis"
                            x={tick.x}
                            y={height - 6}
                            text-anchor={
                                i === 0
                                    ? "start"
                                    : i === chart.xTicks.length - 1
                                      ? "end"
                                      : "middle"
                            }
                        >
                            {tick.label}
                        </text>
                    ))}
                </svg>
            ) : (
                <p class="inline-msg">
                    This source has no latency values for the operation.
                </p>
            )}
            <svg
                class="chart op-bars"
                viewBox={`0 0 ${width} ${barsHeight}`}
                role="img"
                aria-label={`Requests over the last ${range}. Arrow keys read each bucket.`}
                tabIndex={0}
                onKeyDown={step}
                onPointerMove={at}
                onPointerLeave={() => setHover(null)}
            >
                {chart.bars.map((bar) => {
                    const h = Math.max(
                        1,
                        (bar.count / chart.barMax) * (barsHeight - 8),
                    );
                    const bad = Math.min(
                        h,
                        (bar.errors / chart.barMax) * (barsHeight - 8),
                    );
                    return (
                        <g key={bar.x}>
                            <rect
                                class="bar"
                                x={bar.x}
                                y={barsHeight - 2 - h}
                                width={bar.width}
                                height={h}
                            />
                            {bad > 0 && (
                                <rect
                                    class="bar err"
                                    x={bar.x}
                                    y={barsHeight - 2 - bad}
                                    width={bar.width}
                                    height={Math.max(1, bad)}
                                />
                            )}
                        </g>
                    );
                })}
            </svg>
            <div class="legend">
                {chart.lines.map((line) => (
                    <span key={line.key}>
                        <i style={{ background: SWATCH[line.key] }} />
                        {line.key}
                    </span>
                ))}
                {chart.limit && (
                    <span>
                        <i style={{ background: "var(--color-error)" }} />
                        monitor threshold
                    </span>
                )}
                {chart.band && (
                    <span>
                        <i style={{ background: "var(--color-error-soft)" }} />
                        breached
                    </span>
                )}
                <span>
                    <i style={{ background: "var(--chart-mid)" }} />
                    requests
                </span>
                <span>
                    <i style={{ background: "var(--color-error)" }} />
                    errors
                </span>
            </div>
            <p class="op-readout meta muted small" aria-live="polite">
                {shown
                    ? [
                          formatTime(shown.t, "HH:mm:ss"),
                          `${shown.count} requests`,
                          shown.errors ? `${shown.errors} errors` : "",
                          ...(shown.latency_ms
                              ? (["p50", "p95", "p99"] as const).map((k) =>
                                    shown.latency_ms![k] == null
                                        ? ""
                                        : `${k} ${fmtLatency(shown.latency_ms![k]!)}`,
                                )
                              : []),
                      ]
                          .filter(Boolean)
                          .join(" · ")
                    : "Move over the chart, or focus it and use the arrow keys, to read a bucket."}
            </p>
        </div>
    );
}
