import { Fragment } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import { fmtMs } from "../explorer";
import {
    type Monitor,
    type MonitorProposal,
    type OperationFilter,
    type OperationGroup,
    type OperationLine,
    type OperationRow,
    type OperationSort,
    type OperationSummary,
    type TrendMeta,
    NO_OPERATION_FILTER,
    classHeading,
    errorClasses,
    errorTone,
    filterOperations,
    fmtRate,
    operationGroups,
    operationMethods,
    operationServices,
    p95Tone,
    pickOperation,
    pinState,
    requestsPerMinute,
    routeWithin,
    showOperation,
    trendHeading,
    windowName,
} from "../operations";
import { Icon, num, useAutoLoad } from "./UI";
import { TrendChange, TrendSpark } from "./Trend";
import { MethodText } from "./MethodText";

// Operations per page: the rows that fit a 1080p screen. "Show more" adds a page, asking the server for more
// operations when it has them; its own cap is in MoreNote.
export const OPERATION_PAGE = 20;

// With several sources the figures stay apart: two sources may log the same requests
export function OperationStrip({ summary }: { summary: OperationSummary }) {
    const several = summary.sources.length > 1;
    return (
        <dl class="op-strip">
            {summary.sources.map((s) => (
                <Fragment key={s.source}>
                    <div>
                        <dt>{several ? `req/min · ${s.source}` : "req/min"}</dt>
                        <dd>{fmtRate(s.rpm)}</dd>
                    </div>
                    <div>
                        <dt>{several ? `err % · ${s.source}` : "err %"}</dt>
                        <dd class={errorTone(s.errorPct)}>
                            {s.errorPct ?? "—"}
                        </dd>
                    </div>
                </Fragment>
            ))}
            <div>
                <dt>
                    {several && summary.p95
                        ? `p95 (slowest · ${summary.p95.source})`
                        : "p95 (slowest)"}
                </dt>
                <dd class={p95Tone(summary.p95?.value)}>
                    {summary.p95 ? fmtMs(summary.p95.value) : "—"}
                </dd>
            </div>
            <div>
                <dt>operations</dt>
                <dd>{summary.operations}</dd>
            </div>
        </dl>
    );
}
function SortHeader({
    sort,
    value,
    children,
}: {
    sort: OperationSort;
    value: "rpm" | "err" | "p95";
    children: string;
}) {
    const on = (sort || "rpm") === value;
    return (
        <th class="num" aria-sort={on ? "descending" : undefined}>
            <button
                class="op-sort"
                aria-pressed={on}
                title={`Largest ${children} first`}
                onClick={() =>
                    pickOperation({ sort: value === "rpm" ? "" : value })
                }
            >
                {children}
                {on ? " ↓" : ""}
            </button>
        </th>
    );
}
// An err % as the table writes it: "—" without a figure, a muted "–" for no failures at all
function Failed({ value }: { value: number | null | undefined }) {
    if (value == null) return <>—</>;
    if (value === 0)
        return (
            <span class="op-zero" title="No failed requests">
                –
            </span>
        );
    return <>{value}</>;
}
// The mark of a watched operation: a pin that is not a button, since the row opens the operation (where Watch is)
function PinMark({ pin }: { pin: ReturnType<typeof pinState> }) {
    return (
        <span
            class={`op-pin ${pin.state}${pin.edit ? " edit" : ""}`}
            role="img"
            aria-label={pin.text}
            title={pin.text}
        >
            <Icon name="pin" />
        </span>
    );
}
// One service's rows as the page draws them: none when folded
interface Section {
    group: OperationGroup;
    expanded: boolean;
    rows: OperationLine[];
}
// The operations of a service, or of one source, one line each and grouped by service. `showSource` adds a column
// naming the source of each line. The table filters by route, method and service, and shows OPERATION_PAGE rows at a time.
export function OperationTable({
    lines,
    instance,
    range,
    sort,
    showSource,
    trend,
    monitors,
    proposals,
    scope,
    more,
}: {
    lines: OperationLine[];
    instance: string;
    range: string;
    sort: OperationSort;
    showSource: boolean;
    trend: TrendMeta | null;
    monitors: Monitor[];
    proposals: MonitorProposal[];
    // What the table lists (environment, service, source, window): another one starts the filter and page again
    scope: string;
    // Asks for the next operations, when the server has more than it sent
    more?: () => void;
}) {
    const [filter, setFilter] = useState<OperationFilter>(NO_OPERATION_FILTER);
    const [shown, setShown] = useState(OPERATION_PAGE);
    const [folded, setFolded] = useState<string[]>([]);
    const wrapRef = useRef<HTMLDivElement>(null);
    const filterRef = useRef<HTMLInputElement>(null);
    // The filter, the page and the folds start again for another scope; a refresh or more operations keep them
    useEffect(() => {
        setFilter(NO_OPERATION_FILTER);
        setShown(OPERATION_PAGE);
        setFolded([]);
    }, [scope]);
    // "/" focuses the filter of the table that holds the focus, or of the first table; it never takes a "/" typed
    // into a field, and steps aside while a dialog is open
    useEffect(() => {
        const onKey = (e: KeyboardEvent) => {
            if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey) return;
            const target = e.target as HTMLElement | null;
            if (
                target?.closest?.(
                    "input, textarea, select, [contenteditable='true']",
                )
            )
                return;
            if (document.querySelector("dialog[open]")) return;
            const tables = [
                ...document.querySelectorAll<HTMLElement>(".op-table-wrap"),
            ];
            const current =
                tables.find((t) => t.contains(document.activeElement)) ??
                tables[0];
            if (!current || current !== wrapRef.current) return;
            e.preventDefault();
            filterRef.current?.focus();
        };
        document.addEventListener("keydown", onKey);
        return () => document.removeEventListener("keydown", onKey);
    }, []);
    // ↑ and ↓ move between the operations of the table; a field keeps its own arrow keys
    const moveRow = (e: KeyboardEvent) => {
        if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
        const links = [
            ...(wrapRef.current?.querySelectorAll<HTMLButtonElement>(
                ".op-row .op-link",
            ) ?? []),
        ];
        const at = links.indexOf(e.target as HTMLButtonElement);
        if (at < 0) return;
        e.preventDefault();
        const next = Math.min(
            links.length - 1,
            Math.max(0, at + (e.key === "ArrowDown" ? 1 : -1)),
        );
        links[next]?.focus();
    };
    // A row opens the detail page of its operation, read from the source of that line
    const open = (source: string, row: OperationRow) => () =>
        row.operation &&
        showOperation(instance, {
            service: row.service,
            method: row.method || "",
            operation: row.operation,
            source,
        });
    // The failure classes are read from all lines, so their columns stay put while the filter narrows the rows
    const classes = errorClasses(lines),
        byClass = classes.length >= 2,
        matching = filterOperations(lines, filter),
        groups = operationGroups(matching, sort, classes),
        methods = operationMethods(lines),
        services = operationServices(lines),
        filtered = !!(filter.text || filter.method || filter.service),
        // Operation, req/min, err % and p95, then the source, a column per failure class and the trend
        columns =
            4 +
            (showSource ? 1 : 0) +
            (byClass ? classes.length : 0) +
            (trend ? 2 : 0);
    // Rows fill up the page across the open groups; a group left without a row on this page is not drawn
    let left = shown,
        openRows = 0;
    const sections = groups.flatMap((group): Section[] => {
        const expanded = !folded.includes(group.key);
        if (!expanded) return [{ group, expanded, rows: [] }];
        openRows += group.lines.length;
        const rows = group.lines.slice(0, Math.max(0, left));
        left -= rows.length;
        return rows.length ? [{ group, expanded, rows }] : [];
    });
    const rendered = sections.reduce((n, s) => n + s.rows.length, 0),
        unrendered = openRows - rendered;
    // Rows already read are shown as the table is scrolled down; reading more from Graylog reruns every search of the
    // listing, so that stays a button
    const foot = useRef<HTMLDivElement>(null);
    useAutoLoad(foot, unrendered > 0, () =>
        setShown((n) => n + OPERATION_PAGE),
    );
    const toggle = (key: string) =>
        setFolded((f) =>
            f.includes(key) ? f.filter((k) => k !== key) : [...f, key],
        );
    return (
        <div class="op-table-wrap" ref={wrapRef} onKeyDown={moveRow}>
            <div class="op-filter" role="search">
                <label class="op-filter-route">
                    <span>Route</span>
                    <input
                        ref={filterRef}
                        type="search"
                        value={filter.text}
                        placeholder="Filter by route"
                        title="Press / to focus this filter"
                        onInput={(e) => {
                            const text = e.currentTarget.value;
                            setFilter((f) => ({ ...f, text }));
                            setShown(OPERATION_PAGE);
                        }}
                    />
                </label>
                {methods.length > 1 && (
                    <label>
                        <span>Method</span>
                        <select
                            value={filter.method}
                            onChange={(e) => {
                                const method = e.currentTarget.value;
                                setFilter((f) => ({ ...f, method }));
                                setShown(OPERATION_PAGE);
                            }}
                        >
                            <option value="">All methods</option>
                            {methods.map((m) => (
                                <option key={m} value={m}>
                                    {m}
                                </option>
                            ))}
                        </select>
                    </label>
                )}
                {services.length > 1 && (
                    <label>
                        <span>Service</span>
                        <select
                            value={filter.service}
                            onChange={(e) => {
                                const service = e.currentTarget.value;
                                setFilter((f) => ({ ...f, service }));
                                setShown(OPERATION_PAGE);
                            }}
                        >
                            <option value="">All services</option>
                            {services.map((s) => (
                                <option key={s} value={s}>
                                    {s}
                                </option>
                            ))}
                        </select>
                    </label>
                )}
                {filtered && (
                    <button
                        class="btn sm"
                        onClick={() => {
                            setFilter(NO_OPERATION_FILTER);
                            setShown(OPERATION_PAGE);
                        }}
                    >
                        Clear filter
                    </button>
                )}
            </div>
            <div class="op-scroll">
                <table class="op-table">
                    <thead>
                        <tr>
                            <th scope="col">Operation</th>
                            {showSource && <th scope="col">Source</th>}
                            <SortHeader sort={sort} value="rpm">
                                req/min
                            </SortHeader>
                            <SortHeader sort={sort} value="err">
                                err %
                            </SortHeader>
                            {byClass &&
                                classes.map((c) => (
                                    <th
                                        key={c}
                                        scope="col"
                                        class="num op-hide-sm"
                                    >
                                        {classHeading(c)}
                                    </th>
                                ))}
                            <SortHeader sort={sort} value="p95">
                                p95
                            </SortHeader>
                            {trend && (
                                <>
                                    <th scope="col" class="op-hide-sm">
                                        {windowName(range)}
                                    </th>
                                    <th scope="col" class="num op-hide-sm">
                                        {trendHeading(trend)}
                                    </th>
                                </>
                            )}
                        </tr>
                    </thead>
                    {!matching.length && (
                        <tbody>
                            <tr>
                                <td colSpan={columns} class="muted">
                                    No operation matches the filter.
                                </td>
                            </tr>
                        </tbody>
                    )}
                    {sections.map(({ group, expanded, rows }) => {
                        const errorCell = (
                            value: number | null | undefined,
                            extra = "",
                        ) => (
                            <td class={`num ${errorTone(value)}${extra}`}>
                                <Failed value={value} />
                            </td>
                        );
                        return (
                            <tbody key={group.key} class="op-group-body">
                                <tr class="op-group">
                                    <th scope="rowgroup">
                                        <button
                                            class="op-fold"
                                            aria-expanded={expanded}
                                            onClick={() => toggle(group.key)}
                                        >
                                            <span>
                                                {group.service ||
                                                    "(no service)"}
                                            </span>{" "}
                                            <span class="muted small">
                                                {group.lines.length}{" "}
                                                {group.lines.length === 1
                                                    ? "operation"
                                                    : "operations"}
                                            </span>
                                        </button>
                                    </th>
                                    {showSource && (
                                        <td>
                                            <span class="badge mono">
                                                {group.source}
                                            </span>
                                        </td>
                                    )}
                                    <td
                                        class="num"
                                        title={`${num(group.count)} requests`}
                                    >
                                        {fmtRate(
                                            requestsPerMinute(
                                                group.count,
                                                range,
                                            ),
                                        )}
                                    </td>
                                    {errorCell(group.errorPct)}
                                    {byClass &&
                                        classes.map((c) => (
                                            <Fragment key={c}>
                                                {errorCell(
                                                    group.errorPctByClass[c],
                                                    " op-hide-sm",
                                                )}
                                            </Fragment>
                                        ))}
                                    <td
                                        class={`num ${p95Tone(group.p95)}`}
                                        title="The slowest operation of the service: a service's p95 cannot be combined from its operations"
                                    >
                                        {group.p95 == null
                                            ? "—"
                                            : fmtMs(group.p95)}
                                    </td>
                                    {trend && (
                                        <>
                                            <td class="op-hide-sm" />
                                            <td class="op-hide-sm" />
                                        </>
                                    )}
                                </tr>
                                {rows.map(({ source, kind, row }) => {
                                    const pin = pinState(
                                        monitors,
                                        proposals,
                                        row.key,
                                        source,
                                    );
                                    return (
                                        <tr
                                            key={`${source}\n${row.key}`}
                                            class="op-row"
                                            onClick={open(source, row)}
                                        >
                                            <td class="op-name">
                                                <button
                                                    class="op-link mono"
                                                    title={`${row.method} ${row.operation}`}
                                                >
                                                    <MethodText
                                                        text={row.method || ""}
                                                    />{" "}
                                                    {routeWithin(
                                                        row.service,
                                                        row.operation,
                                                    )}
                                                </button>
                                                {pin.state !== "off" && (
                                                    <PinMark pin={pin} />
                                                )}
                                            </td>
                                            {showSource && (
                                                <td>
                                                    <span
                                                        class="badge mono"
                                                        title={kind}
                                                    >
                                                        {source}
                                                    </span>
                                                </td>
                                            )}
                                            <td
                                                class="num"
                                                title={`${num(row.count)} requests`}
                                            >
                                                {fmtRate(
                                                    requestsPerMinute(
                                                        row.count,
                                                        range,
                                                    ),
                                                )}
                                            </td>
                                            {errorCell(row.error_pct)}
                                            {byClass &&
                                                classes.map((c) => (
                                                    <Fragment key={c}>
                                                        {errorCell(
                                                            row
                                                                .error_pct_by_class?.[
                                                                c
                                                            ],
                                                            " op-hide-sm",
                                                        )}
                                                    </Fragment>
                                                ))}
                                            <td
                                                class={`num ${p95Tone(row.latency_ms?.p95)}`}
                                            >
                                                {row.latency_ms?.p95 == null
                                                    ? "—"
                                                    : fmtMs(row.latency_ms.p95)}
                                            </td>
                                            {trend && (
                                                <>
                                                    <td class="op-hide-sm">
                                                        <TrendSpark
                                                            trend={row.trend}
                                                            meta={trend}
                                                            range={range}
                                                        />
                                                    </td>
                                                    <td class="num op-hide-sm">
                                                        <TrendChange
                                                            trend={row.trend}
                                                            count={row.count}
                                                            meta={trend}
                                                        />
                                                    </td>
                                                </>
                                            )}
                                        </tr>
                                    );
                                })}
                            </tbody>
                        );
                    })}
                </table>
            </div>
            <div class="op-foot" ref={foot}>
                <span class="muted small" aria-live="polite">
                    {!matching.length
                        ? ""
                        : more && unrendered <= 0
                          ? `Showing the ${rendered} busiest operations`
                          : `Showing ${rendered} of ${matching.length} operations`}
                </span>
                {unrendered > 0 ? (
                    <button
                        class="btn sm"
                        onClick={() => setShown((n) => n + OPERATION_PAGE)}
                    >
                        Show {Math.min(OPERATION_PAGE, unrendered)} more
                    </button>
                ) : (
                    more && (
                        <button
                            class="btn sm"
                            onClick={() => {
                                setShown((n) => n + OPERATION_PAGE);
                                more();
                            }}
                        >
                            Load up to {OPERATION_PAGE} more
                        </button>
                    )
                )}
            </div>
        </div>
    );
}
