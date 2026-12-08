import { type ConfigCheck, checkSummary } from "../operations";
import { num } from "./UI";
import { MethodText } from "./MethodText";

const TONE = { ok: "ok", warning: "warn", broken: "fail", unchecked: "info" };

// What configure(action="check") found: whether each approved source still fits the logs
export function ConfigCheckCard({
    check,
    update,
    close,
}: {
    check: ConfigCheck;
    update: () => void;
    close: () => void;
}) {
    return (
        <div class="card op-check" role="status">
            <div class="card-head">
                <h2>Configuration check</h2>
                <span class="muted small">{checkSummary(check)}</span>
                <span class="spacer" />
                <button class="btn sm primary" onClick={update}>
                    Ask the agent to update…
                </button>
                <button class="btn sm" onClick={close}>
                    Close
                </button>
            </div>
            {check.sources.map((s) => (
                <div class="op-failure" key={s.name}>
                    <span class={`badge ${TONE[s.state]}`}>{s.state}</span>
                    <b class="small">{s.name}</b>
                    <span class="small muted">{num(s.messages)} messages</span>
                    {s.problems.map((p) => (
                        <p class="small bad-text" key={p}>
                            {p}
                        </p>
                    ))}
                    {s.warnings.map((w) => (
                        <p class="small warn-text" key={w}>
                            {w}
                        </p>
                    ))}
                    {s.unchecked && <p class="small muted">{s.unchecked}</p>}
                    {s.uncounted_codes && (
                        <p class="small muted">
                            Codes no failure rule counts:{" "}
                            {s.uncounted_codes
                                .map((c) => `${c.value} (${num(c.requests)})`)
                                .join(", ")}
                        </p>
                    )}
                </div>
            ))}
            {check.monitors.map((m) => (
                <div class="op-failure" key={`${m.operation}\n${m.source}`}>
                    <span class={`badge ${m.problem ? "fail" : "warn"}`}>
                        monitor
                    </span>
                    <span class="mono small">
                        <MethodText text={m.operation} />
                    </span>
                    <p class={`small ${m.problem ? "bad-text" : "warn-text"}`}>
                        {m.problem || m.warning}
                    </p>
                </div>
            ))}
            {check.truncated && (
                <p class="inline-msg">
                    The list was cut to the output limit; ask the agent for the
                    rest.
                </p>
            )}
        </div>
    );
}
