import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { spawn } from "node:child_process";
import assert from "node:assert/strict";
const source = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const temp = fs.mkdtempSync(path.join(os.tmpdir(), "design-checker-"));
const fixture = path.join(temp, "frontend");
const src = path.join(fixture, "src");
const script = path.join(fixture, "scripts", "check-design-system.mjs");
const entry = path.join(src, "Example.tsx");
let runNumber = 0;
function run() {
    const id = runNumber++;
    const stdoutPath = path.join(temp, `stdout-${id}.log`);
    const stderrPath = path.join(temp, `stderr-${id}.log`);
    const stdout = fs.openSync(stdoutPath, "w");
    const stderr = fs.openSync(stderrPath, "w");
    return new Promise((resolve) => {
        const child = spawn(process.execPath, [script], { stdio: ["ignore", stdout, stderr] });
        let finished = false;
        const finish = (status, error) => {
            if (finished) return;
            finished = true;
            fs.closeSync(stdout);
            fs.closeSync(stderr);
            resolve({
                status,
                stdout: fs.readFileSync(stdoutPath, "utf8"),
                stderr: fs.readFileSync(stderrPath, "utf8"),
                error,
            });
        };
        child.once("error", (error) => finish(null, error));
        child.once("close", (status) => finish(status));
    });
}
async function reject(code, expected) {
    fs.writeFileSync(entry, code);
    const result = await run();
    assert.equal(result.status, 1, result.stdout + result.stderr);
    assert.match(result.stderr, expected);
}
try {
    for (const dir of [path.dirname(script), path.join(src, "lib")]) fs.mkdirSync(dir, { recursive: true });
    fs.copyFileSync(path.join(source, "scripts/check-design-system.mjs"), script);
    fs.copyFileSync(path.join(source, "src/index.css"), path.join(src, "index.css"));
    fs.copyFileSync(path.join(source, "src/lib/use-mobile.ts"), path.join(src, "lib/use-mobile.ts"));
    fs.copyFileSync(path.resolve(source, "../DESIGN.md"), path.join(temp, "DESIGN.md"));
    fs.writeFileSync(path.join(fixture, "package.json"), JSON.stringify({ name: "fixture", type: "module" }));
    fs.writeFileSync(path.join(fixture, "package-lock.json"), JSON.stringify({ packages: {} }));
    fs.symlinkSync(path.join(source, "node_modules"), path.join(fixture, "node_modules"), "junction");
    fs.writeFileSync(entry, 'export const Example = () => <div className="ui-card text-sm/5 text-muted-foreground"/>;');
    const clean = await run();
    assert.equal(clean.status, 0, clean.stdout + clean.stderr);
    assert.match(clean.stderr, /DS-W0[12]/);
    fs.writeFileSync(
        entry,
        'export const Example = () => <div className="grid gap-3 p-4 text-sm/5 text-muted-foreground sm:gap-6"/>;',
    );
    const native = await run();
    assert.equal(native.status, 0, native.stdout + native.stderr);
    fs.writeFileSync(
        entry,
        'const map = { a: "gap-2", b: "gap-4" }; export const Example = ({ ok, key }) => <div className={`p-3 ${ok ? "text-sm/5" : "text-xs/4"} ${map[key]}`}/>;',
    );
    const staticLookup = await run();
    assert.equal(staticLookup.status, 0, staticLookup.stdout + staticLookup.stderr);
    await reject('export const Example = () => <div className="bg-red-500"/>;', /DS-005/);
    await reject('export const Example = () => <div className="data-open:animate-in"/>;', /DS-015/);
    await reject('export const Example = () => <div className="ui-no-such-format"/>;', /DS-014/);
    await reject('export const Example = () => <div className="p-ui-md"/>;', /DS-018/);
    await reject('export const Example = () => <div className="ds-panel"/>;', /DS-024/);
    await reject('export const Example = () => <div className="md:ds-stack"/>;', /DS-024/);
    await reject(
        'const recipes = { panel: "ds-panel" }; export const Example = () => <div className={recipes.panel}/>;',
        /DS-024/,
    );
    await reject(
        'const recipes = ["bg-red-500"]; export const Example = () => <div className={recipes[0]}/>;',
        /DS-005/,
    );
    fs.writeFileSync(
        path.join(src, "recipes.ts"),
        'export const importedRetired = "ds-panel"; export const importedAllowed = "flex gap-3";',
    );
    await reject(
        'import { importedRetired } from "./recipes"; export const Example = () => <div className={importedRetired}/>;',
        /DS-024/,
    );
    fs.writeFileSync(
        entry,
        'import { importedAllowed } from "./recipes"; export const Example = () => <div className={importedAllowed}/>;',
    );
    const importedRecipe = await run();
    assert.equal(importedRecipe.status, 0, importedRecipe.stdout + importedRecipe.stderr);
    await reject('export const Example = () => <div className="text-body-md"/>;', /DS-019/);
    await reject('export const Example = () => <div className="text-ink"/>;', /DS-020/);
    await reject('export const Example = () => <div className="rounded-pill"/>;', /DS-022/);
    await reject('export const Example = () => <div className="w-(--missing-token)"/>;', /DS-021/);
    fs.writeFileSync(
        entry,
        'export const Example = () => <div className="[--layout-gap:0.5rem] gap-[var(--layout-gap,0.75rem)]"/>;',
    );
    const componentLocalVariable = await run();
    assert.equal(componentLocalVariable.status, 0, componentLocalVariable.stdout + componentLocalVariable.stderr);
    await reject("export const Example = ({ size }) => <div className={`gap-${size}`}/>;", /DS-023/);
    await reject('export const Example = ({ tone }) => <div className={"text-" + tone}/>;', /DS-023/);
    await reject("export const Example = () => <div style={({padding: 11})}/>;", /DS-008/);
    await reject('import { Plus as AddIcon } from "lucide-react"; export const Example = () => <AddIcon/>;', /DS-012/);
    await reject('import { Plus } from "lucide-react"; export const Example = () => <Plus size={16}/>;', /DS-012/);
    await reject('export const Example = () => <div className="bg-white"/>;', /DS-005/);
    await reject('export const Example = () => <div className="text-black"/>;', /DS-005/);
    await reject('export const Example = () => <input type="checkbox"/>;', /DS-011/);
    await reject('export const Example = () => <input type="radio"/>;', /DS-011/);
    await reject('export const Example = () => <input type={"checkbox"}/>;', /DS-011/);
    await reject(
        'import { cn } from "./utils"; export const Example = ({active}) => <div className={cn({"bg-red-500": active})}/>;',
        /DS-005/,
    );
    await reject(
        'const visualClass = "bg-red-500"; export const Example = () => <div className={visualClass}/>;',
        /DS-005/,
    );
    await reject(
        "const visualStyle = { padding: 12 }; export const Example = () => <div style={visualStyle}/>;",
        /DS-008/,
    );
    await reject("export const Example = () => <div style={{ width: 480, height: 240 }}/>;", /DS-008/);
    await reject('export async function loadStyles() { await import("./rogue.css"); }', /DS-003/);
    await reject('import Button from "@mui/material/Button"; export const Example = () => <Button/>;', /DS-001/);
    fs.writeFileSync(entry, 'export const Example = () => <div className="ui-card"/>;');
    fs.writeFileSync(path.join(src, "rogue.css"), "body{}");
    assert.match((await run()).stderr, /DS-003/);
    fs.unlinkSync(path.join(src, "rogue.css"));
    const cssPath = path.join(src, "index.css");
    fs.writeFileSync(
        cssPath,
        fs.readFileSync(cssPath, "utf8").replace("--background: #fafafa;", "--background: #ffffff;"),
    );
    assert.match((await run()).stderr, /DS-016/);
    fs.copyFileSync(path.join(source, "src/index.css"), cssPath);
    fs.appendFileSync(
        cssPath,
        "\n.ui-fixture-duplicate { @apply flex flex-col gap-3; }\n.ui-fixture-duplicate-two { @apply flex flex-col gap-3; }\n",
    );
    assert.match((await run()).stderr, /DS-017/);

    const migratedCss = fs.readFileSync(cssPath, "utf8");
    for (const selector of [
        "ui-card-description",
        "ui-chart-description",
        "ui-alert-title",
        "ui-alert-description",
        "ui-page-header-status",
        "ui-chart-table-content",
        "ui-progress-track",
        "ui-combobox-content",
        "ui-run-indeterminate",
        "ui-truncated-cell-help",
        "ui-data-table-search-input",
        "ui-calendar-hidden",
        "ui-code-copy-icon",
        "ui-help-icon",
        "ui-language-globe",
    ]) {
        assert.doesNotMatch(migratedCss, new RegExp(`\\.${selector}\\b`), `obsolete selector remains: ${selector}`);
    }
    console.log("Design checker regression fixtures passed (valid cases + 28 rejection cases).");
} finally {
    fs.rmSync(temp, { recursive: true, force: true });
}
