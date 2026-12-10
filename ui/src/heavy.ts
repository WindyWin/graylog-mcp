import { signal } from "@preact/signals";

// Length of a window such as "15m", "1h", "24h" or "7d" in minutes; 0 for anything else
export function windowMinutes(range: string) {
    const match = /^(\d+)([mhd])$/.exec(range);
    return match
        ? Number(match[1]) *
              { m: 1, h: 60, d: 1440 }[match[2] as "m" | "h" | "d"]
        : 0;
}
// A window longer than a day reads days of logs in every search: on a busy environment that takes long and loads the
// Graylog cluster, so its searches run only once the reader has agreed, and leave out the trend against the period
// before, which would read as much again
export const HEAVY_MINUTES = 1440;
export const isHeavy = (range: string) => windowMinutes(range) > HEAVY_MINUTES;
// The trend compares with the window before: it doubles the searches, so only windows of a day or less have one
export const trendFor = (range: string) => !isHeavy(range);
// What the reader agreed to load in this tab, as "<what>|<window>": the Overview, or the operations of one environment
const allowed = signal<ReadonlySet<string>>(new Set());
export const heavyAllowed = (what: string, range: string) =>
    !isHeavy(range) || allowed.value.has(`${what}|${range}`);
export function allowHeavy(what: string, range: string) {
    allowed.value = new Set([...allowed.value, `${what}|${range}`]);
}
