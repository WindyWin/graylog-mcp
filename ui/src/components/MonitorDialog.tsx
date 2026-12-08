import { useEffect, useState } from "preact/hooks";
import { api, errorText } from "../api";
import { toast } from "../store";
import {
    type Backtest,
    type OperationAnswer,
    type RuleField,
    configureOperation,
    dialogMonitor,
    backtestSummary,
    formRules,
    isRemoving,
    lacksLatency,
    loadBacktest,
    loadOperationStatus,
    monitorDialog,
    monitorForm,
    monitorProposals,
    operationChoices,
    operationP95,
    operationStatuses,
    watches,
} from "../operations";
import { AsyncButton, Dialog, timeAgo } from "./UI";

const NO_FORM = monitorForm();

function RuleRow({
    label,
    before,
    after,
    field,
    step,
    change,
    unavailable,
}: {
    label: string;
    before: string;
    after?: string;
    field: RuleField;
    step: number;
    change: (field: RuleField) => void;
    // Why the rule cannot be used with this source; the row is then off and disabled
    unavailable?: string;
}) {
    return (
        <div class="op-rule-row">
            <input
                type="checkbox"
                aria-label={label}
                disabled={!!unavailable}
                checked={field.on && !unavailable}
                onChange={(e) =>
                    change({ ...field, on: e.currentTarget.checked })
                }
            />
            <div class="op-ctl">
                {before}
                <input
                    type="number"
                    min="0"
                    step={step}
                    aria-label={`${label} limit`}
                    disabled={!!unavailable}
                    value={field.value}
                    onInput={(e) =>
                        change({ on: true, value: e.currentTarget.value })
                    }
                />
                {after}
                {unavailable && (
                    <span class="muted small">({unavailable})</span>
                )}
            </div>
        </div>
    );
}

// Adds a monitor or edits one, for the operation and source that openMonitor() was given. Saving
// only proposes the change; it takes effect once approved on the Watchlist.
export function MonitorDialog() {
    const open = monitorDialog.value,
        instance = open?.instance ?? "",
        data = operationStatuses.value[instance];
    const [answer, setAnswer] = useState<OperationAnswer | null>(null),
        [loadError, setLoadError] = useState(""),
        [ready, setReady] = useState(false),
        [operation, setOperation] = useState(""),
        [source, setSource] = useState(""),
        [form, setForm] = useState(NO_FORM),
        [formError, setFormError] = useState(""),
        // The backtest of the rules as they were when it ran; it is shown only while they are unchanged
        [test, setTest] = useState<{
            key: string;
            result?: Backtest;
            error?: string;
        } | null>(null);
    // Switch to an operation: the rules of its monitor (as a pending proposal would leave it) when it
    // has one, else the defaults
    const choose = (key: string, from: string, found = answer) => {
        const status = operationStatuses.value[instance];
        const { monitor } = dialogMonitor(
            status?.monitors ?? [],
            status ? monitorProposals(status) : [],
            key,
            from,
        );
        const chosen = monitor?.source || from;
        setOperation(key);
        setSource(chosen);
        setForm(
            monitorForm(
                monitor,
                operationP95(found, key, chosen),
                !lacksLatency(status?.workloads ?? [], chosen),
            ),
        );
        setFormError("");
    };
    useEffect(() => {
        if (!open) return;
        let live = true;
        setReady(false);
        setAnswer(null);
        setLoadError("");
        setOperation("");
        setSource("");
        setForm(NO_FORM);
        setFormError("");
        setTest(null);
        const params = new URLSearchParams({
            instance: open.instance,
            range: "1h",
            level: "operation",
        });
        void Promise.allSettled([
            api<OperationAnswer>(`/api/explorer?${params}`),
            loadOperationStatus(open.instance),
        ]).then(([operations, status]) => {
            if (!live) return;
            const found =
                operations.status === "fulfilled" ? operations.value : null;
            setAnswer(found);
            setLoadError(
                operations.status === "rejected"
                    ? `Could not load the operations: ${errorText(operations.reason)}`
                    : status.status === "rejected"
                      ? `Could not read the current monitors: ${errorText(status.reason)}`
                      : "",
            );
            choose(open.operation, open.source, found);
            setReady(true);
        });
        return () => {
            live = false;
        };
    }, [open]);
    const close = () => {
        monitorDialog.value = null;
    };
    const proposals = data ? monitorProposals(data) : [],
        { active: monitor, pending } = dialogMonitor(
            data?.monitors ?? [],
            proposals,
            operation,
            source,
        ),
        removing = isRemoving(proposals, operation, source),
        noLatency = lacksLatency(data?.workloads ?? [], source),
        // A source without latency cannot judge p95, whatever the form held when the source changed
        { rules, window, error } = formRules(
            noLatency ? { ...form, p95: { ...form.p95, on: false } } : form,
        );
    const testBody = {
            operation,
            source,
            rules,
            window,
            baseline: form.baseline,
        },
        testKey = JSON.stringify([instance, testBody]),
        shown = test?.key === testKey ? test : null,
        summary = shown?.result ? backtestSummary(shown.result) : null;
    // A breakdown without rows leaves nothing to pick from: type the key instead
    const listed = !!answer?.sources.some((s) => s.rows.length);
    const choices = operationChoices(
        answer,
        data?.workloads ?? [],
        open ?? undefined,
    );
    // A pending proposal that held only this monitor is replaced by what is proposed now
    const rejectEarlier = async (): Promise<"" | "rejected" | "failed"> => {
        if (!pending?.alone) return "";
        try {
            await configureOperation(instance, {
                action: "reject",
                id: pending.proposal.id,
            });
            return "rejected";
        } catch {
            return "failed";
        }
    };
    const proposedToast = (
        done: string,
        earlier: "" | "rejected" | "failed",
        next: string,
    ): [string, string] =>
        earlier === "failed"
            ? [
                  `${done}, but could not reject the earlier proposal ${pending?.proposal.id}; reject it on the Watchlist`,
                  "fail",
              ]
            : [
                  earlier === "rejected"
                      ? `${done}; earlier proposal ${pending?.proposal.id} rejected, ${next}`
                      : `${done}; ${next}`,
                  "ok",
              ];
    const patch = (part: Partial<typeof form>) => setForm({ ...form, ...part });
    return (
        <Dialog
            open={!!open}
            onClose={close}
            class="layer-dialog"
            aria-labelledby="monitorTitle"
        >
            <div class="modal op-modal">
                <h2 id="monitorTitle">
                    {monitor || pending ? "Edit monitor" : "Add monitor"}
                </h2>
                {!ready ? (
                    <p class="muted">Loading operations…</p>
                ) : (
                    <div class="op-form">
                        {loadError && (
                            <p class="bad-text" role="alert">
                                {loadError}
                            </p>
                        )}
                        {listed ? (
                            <label>
                                Operation
                                <select
                                    value={operation}
                                    onChange={(e) => {
                                        const key = e.currentTarget.value;
                                        const pick = choices
                                            .flatMap((c) => c.operations)
                                            .find((o) => o.key === key);
                                        choose(key, pick?.source ?? "");
                                    }}
                                >
                                    <option value="" disabled>
                                        Choose an operation
                                    </option>
                                    {choices.map((group) => {
                                        const options = group.operations.map(
                                            (o) => (
                                                <option
                                                    key={o.key}
                                                    value={o.key}
                                                >
                                                    {o.title}
                                                </option>
                                            ),
                                        );
                                        return group.service ? (
                                            <optgroup
                                                key={group.service}
                                                label={group.service}
                                            >
                                                {options}
                                            </optgroup>
                                        ) : (
                                            options
                                        );
                                    })}
                                </select>
                            </label>
                        ) : (
                            <>
                                <label>
                                    Source
                                    <select
                                        value={source}
                                        onChange={(e) =>
                                            setSource(e.currentTarget.value)
                                        }
                                    >
                                        <option value="">
                                            Resolve from matching logs
                                        </option>
                                        {data?.workloads
                                            .filter(
                                                (s) => s.kind !== "function",
                                            )
                                            .map((s) => (
                                                <option
                                                    key={s.name}
                                                    value={s.name}
                                                >
                                                    {s.name}
                                                </option>
                                            ))}
                                    </select>
                                </label>
                                <label>
                                    Operation key
                                    <input
                                        value={operation}
                                        onInput={(e) => {
                                            // Title, Remove and the rules follow the same keystroke
                                            const key = e.currentTarget.value;
                                            if (
                                                data?.monitors.some((m) =>
                                                    watches(m, key, source),
                                                )
                                            )
                                                choose(key, source);
                                            else setOperation(key);
                                        }}
                                        placeholder="orders-api POST /api/orders/{id}/pay"
                                    />
                                </label>
                            </>
                        )}
                        <div class="small muted">Fire when any rule holds</div>
                        <RuleRow
                            label="p95 latency"
                            before="p95 latency >"
                            after="ms"
                            step={100}
                            field={form.p95}
                            change={(p95) => patch({ p95 })}
                            unavailable={
                                noLatency
                                    ? "this source has no latency field"
                                    : undefined
                            }
                        />
                        <RuleRow
                            label="Error rate"
                            before="error rate >"
                            after="%"
                            step={0.5}
                            field={form.err}
                            change={(err) => patch({ err })}
                        />
                        <RuleRow
                            label="Traffic"
                            before="traffic <"
                            after="% of baseline"
                            step={5}
                            field={form.traffic}
                            change={(traffic) => patch({ traffic })}
                        />
                        <div class="op-rule-row">
                            <input
                                type="checkbox"
                                aria-label="New error code"
                                checked={form.newCode}
                                onChange={(e) =>
                                    patch({ newCode: e.currentTarget.checked })
                                }
                            />
                            <div class="op-ctl">
                                a new error code appears
                                <span class="muted small">
                                    (not seen in the baseline)
                                </span>
                            </div>
                        </div>
                        <div class="op-ctl">
                            for
                            <input
                                type="number"
                                min="1"
                                max="1440"
                                step="1"
                                aria-label="Window in minutes"
                                value={form.keepWindow ? "" : form.minutes}
                                placeholder={form.keepWindow}
                                onInput={(e) =>
                                    patch({
                                        minutes: e.currentTarget.value,
                                        keepWindow: "",
                                    })
                                }
                            />
                            minutes, compared with
                            <select
                                aria-label="Baseline"
                                value={form.baseline}
                                onChange={(e) =>
                                    patch({
                                        baseline: e.currentTarget
                                            .value as typeof form.baseline,
                                    })
                                }
                            >
                                <option value="1d">same time yesterday</option>
                                <option value="7d">same time last week</option>
                            </select>
                        </div>
                        {pending && (
                            <p class="small muted" role="status">
                                Proposal {pending.proposal.id} by{" "}
                                {pending.proposal.author},{" "}
                                {timeAgo(pending.proposal.created)}, already
                                {pending.row.change === "new"
                                    ? " adds "
                                    : " changes "}
                                this monitor; the rules below start from it.{" "}
                                {pending.alone
                                    ? "Saving rejects that proposal and replaces it with yours."
                                    : "It also touches other operations, so it stays open: approving either proposal makes the other one stale."}
                            </p>
                        )}
                        {form.keepWindow && (
                            <p class="small muted">
                                This monitor's window is {form.keepWindow},
                                which is not a whole number of minutes from 1 to
                                1440. It stays as it is; type minutes to replace
                                it.
                            </p>
                        )}
                        {operation && !error && (
                            <div class="op-test">
                                <AsyncButton
                                    class="btn sm"
                                    run={async () => {
                                        try {
                                            setTest({
                                                key: testKey,
                                                result: await loadBacktest(
                                                    instance,
                                                    testBody,
                                                ),
                                            });
                                        } catch (e) {
                                            setTest({
                                                key: testKey,
                                                error: errorText(e),
                                            });
                                        }
                                    }}
                                >
                                    Test on the last 24 hours
                                </AsyncButton>
                                {summary && (
                                    <p
                                        class={`op-preview${summary.fired ? " hot" : ""}`}
                                        role="status"
                                    >
                                        Backtest on the last 24 hours:{" "}
                                        <b>{summary.text}</b>.
                                        {summary.notes.map((note) => (
                                            <span key={note} class="muted">
                                                {" "}
                                                {note}
                                            </span>
                                        ))}
                                        <span class="muted small">
                                            {" "}
                                            {summary.basis}
                                        </span>
                                    </p>
                                )}
                                {shown?.error && (
                                    <p class="bad-text small" role="alert">
                                        {shown.error}
                                    </p>
                                )}
                            </div>
                        )}
                        {operation && error && (
                            <p class="bad-text" role="alert">
                                {error}
                            </p>
                        )}
                        {formError && (
                            <p class="bad-text" role="alert">
                                {formError}
                            </p>
                        )}
                    </div>
                )}
                <div class="actions">
                    {monitor && (
                        <AsyncButton
                            class="btn op-remove"
                            disabled={removing}
                            run={async () => {
                                try {
                                    await configureOperation(instance, {
                                        action: "propose_monitor",
                                        operation: monitor.operation,
                                        rules: [],
                                    });
                                    close();
                                    const earlier = await rejectEarlier();
                                    toast(
                                        ...proposedToast(
                                            "Removal proposed",
                                            earlier,
                                            "approve the removal on the Watchlist",
                                        ),
                                    );
                                } catch (e) {
                                    setFormError(errorText(e));
                                }
                            }}
                        >
                            {removing ? "Removal proposed" : "Remove"}
                        </AsyncButton>
                    )}
                    <button class="btn" onClick={close}>
                        Cancel
                    </button>
                    <AsyncButton
                        class="btn primary"
                        disabled={!ready || !operation.trim() || !!error}
                        run={async () => {
                            try {
                                await configureOperation(instance, {
                                    action: "propose_monitor",
                                    operation,
                                    source,
                                    rules,
                                    window,
                                    baseline: form.baseline,
                                });
                                close();
                                const earlier = await rejectEarlier();
                                toast(
                                    ...proposedToast(
                                        "Monitor proposed",
                                        earlier,
                                        "approve the new one on the Watchlist",
                                    ),
                                );
                            } catch (e) {
                                setFormError(errorText(e));
                            }
                        }}
                    >
                        {monitor ? "Propose changes" : "Propose monitor"}
                    </AsyncButton>
                </div>
            </div>
        </Dialog>
    );
}
