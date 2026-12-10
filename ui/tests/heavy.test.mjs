import { test } from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { stripTypeScriptTypes } from "node:module";

// heavy.ts imports only @preact/signals: load it as a data: module with that import resolved
const source = stripTypeScriptTypes(
    await readFile(new URL("../src/heavy.ts", import.meta.url), "utf8"),
).replaceAll(
    '"@preact/signals"',
    JSON.stringify(import.meta.resolve("@preact/signals")),
);
const heavy = await import(
    `data:text/javascript,${encodeURIComponent(source)}`
);

test("a window longer than a day is heavy and has no trend", () => {
    for (const range of ["15m", "1h", "6h", "24h"]) {
        assert.equal(heavy.isHeavy(range), false, range);
        assert.equal(heavy.trendFor(range), true, range);
    }
    assert.equal(heavy.isHeavy("7d"), true);
    assert.equal(heavy.trendFor("7d"), false);
    assert.equal(heavy.windowMinutes("6h"), 360);
    assert.equal(heavy.windowMinutes("custom"), 0);
});

test("agreeing to a heavy window holds for that screen and window only", () => {
    assert.equal(heavy.heavyAllowed("operations:acme/prod", "7d"), false);
    heavy.allowHeavy("operations:acme/prod", "7d");
    assert.equal(heavy.heavyAllowed("operations:acme/prod", "7d"), true);
    assert.equal(heavy.heavyAllowed("operations:acme/dev", "7d"), false);
    assert.equal(heavy.heavyAllowed("operations:acme/dev", "1h"), true);
});
