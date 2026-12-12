import assert from "node:assert/strict";
import test from "node:test";

import { compareViolations } from "./check-architecture.mjs";

const violation = (rule, from, to) => ({ rule: { name: rule, severity: "error" }, from, to });

test("accepts an exact documented edge", () => {
    const current = [violation("no-feature-to-app", "src/features/a.ts", "src/app/a.ts")];
    assert.deepEqual(compareViolations(current, ["no-feature-to-app|src/features/a.ts|src/app/a.ts"]), {
        newViolations: [],
        staleExceptions: [],
    });
});

test("rejects new edges even when an old edge disappears", () => {
    const current = [violation("no-feature-to-app", "src/features/b.ts", "src/app/a.ts")];
    assert.deepEqual(compareViolations(current, ["no-feature-to-app|src/features/a.ts|src/app/a.ts"]), {
        newViolations: ["no-feature-to-app|src/features/b.ts|src/app/a.ts"],
        staleExceptions: ["no-feature-to-app|src/features/a.ts|src/app/a.ts"],
    });
});

test("rejects rule changes and duplicate identities", () => {
    const edge = violation("no-feature-to-app", "src/features/a.ts", "src/app/a.ts");
    assert.deepEqual(compareViolations([edge], ["no-cross-feature-imports|src/features/a.ts|src/app/a.ts"]), {
        newViolations: ["no-feature-to-app|src/features/a.ts|src/app/a.ts"],
        staleExceptions: ["no-cross-feature-imports|src/features/a.ts|src/app/a.ts"],
    });
    assert.throws(() => compareViolations([edge, edge], []), /Duplicate/);
});
