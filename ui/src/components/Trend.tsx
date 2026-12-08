import {
    type RowTrend,
    type TrendMeta,
    fmtSpan,
    trendChange,
    windowName,
} from "../operations";
import { Sparkline } from "./Charts";

// The requests of one row over the window, one point per bucket
export function TrendSpark({
    trend,
    meta,
    range,
}: {
    trend: RowTrend | null | undefined;
    meta: TrendMeta;
    range: string;
}) {
    return (
        <span
            class="trend-spark"
            title={`Requests per ${fmtSpan(meta.interval_s)}, ${windowName(range)}`}
        >
            <Sparkline values={trend?.spark || []} />
        </span>
    );
}
// The change of the requests against the same window yesterday (or the window before a long one)
export function TrendChange({
    trend,
    count,
    meta,
}: {
    trend: RowTrend | null | undefined;
    count: number;
    meta: TrendMeta;
}) {
    const change = trendChange(trend, count, meta.against, meta.capped);
    return (
        <span class={`trend-delta ${change.tone}`} title={change.title}>
            {change.text}
        </span>
    );
}
