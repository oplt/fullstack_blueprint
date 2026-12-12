import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

export function compareViolations(violations, legacy) {
    const identities = violations
        .filter((violation) => violation.rule.severity === "error")
        .map((violation) => `${violation.rule.name}|${violation.from}|${violation.to}`);
    const current = new Set(identities);
    const expected = new Set(legacy);
    if (current.size !== identities.length || expected.size !== legacy.length) {
        throw new Error("Duplicate architecture violation identity");
    }
    return {
        newViolations: [...current].filter((identity) => !expected.has(identity)).sort(),
        staleExceptions: [...expected].filter((identity) => !current.has(identity)).sort(),
    };
}

function main() {
    const result = spawnSync(
        path.join(root, "node_modules/.bin/depcruise"),
        ["--config", ".dependency-cruiser.cjs", "src", "--output-type", "json"],
        { cwd: root, encoding: "utf8", maxBuffer: 32 * 1024 * 1024 },
    );
    if (result.error) throw result.error;
    if (!result.stdout) throw new Error(result.stderr || "Dependency Cruiser produced no result");
    const report = JSON.parse(result.stdout);
    const legacy = JSON.parse(readFileSync(path.join(root, "architecture-legacy.json"), "utf8"));
    const { newViolations, staleExceptions } = compareViolations(report.summary.violations, legacy);
    for (const identity of newViolations) console.error(`New architecture violation: ${identity}`);
    for (const identity of staleExceptions) console.error(`Remove stale architecture exception: ${identity}`);
    if (newViolations.length || staleExceptions.length) process.exitCode = 1;
    else console.log(`Architecture ratchet passed (${legacy.length} exact legacy edges)`);
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) main();
