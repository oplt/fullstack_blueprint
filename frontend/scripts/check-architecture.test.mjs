import assert from "node:assert/strict";
import test from "node:test";
import dependencyCruiserConfig from "../.dependency-cruiser.cjs";

import { compareViolations } from "./check-architecture.mjs";

const violation = (rule, from, to) => ({ rule: { name: rule, severity: "error" }, from, to });

test("shared frontend directories cannot depend on features or app composition", () => {
    const rule = dependencyCruiserConfig.forbidden.find(
        (candidate) => candidate.name === "no-shared-to-features-or-app",
    );
    assert.ok(rule);
    const sources = [
        "src/api/client.ts",
        "src/config/queryKeys.ts",
        "src/hooks/useDebounce.ts",
        "src/shared/format.ts",
        "src/components/EmptyState.tsx",
    ];
    for (const source of sources) {
        assert.ok(
            rule.from.path.some((pattern) => new RegExp(pattern).test(source)),
            source,
        );
    }
    for (const target of ["src/features/projects/api.ts", "src/app/router.tsx"]) {
        assert.ok(
            rule.to.path.some((pattern) => new RegExp(pattern).test(target)),
            target,
        );
    }
});

test("shared hooks and config stay below UI components", () => {
    const rule = dependencyCruiserConfig.forbidden.find((candidate) => candidate.name === "no-foundation-to-ui");
    assert.ok(rule);
    for (const source of ["src/config/queryKeys.ts", "src/hooks/useDebounce.ts"]) {
        assert.ok(new RegExp(rule.from.path).test(source), source);
    }
    for (const target of ["src/components/EmptyState.tsx", "src/components/ui/button.tsx"]) {
        assert.ok(new RegExp(rule.to.path).test(target), target);
    }
});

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
