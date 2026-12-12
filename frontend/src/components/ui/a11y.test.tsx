import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { describe, expect, it } from "vitest";
import { runStatusAriaLabel } from "../../lib/a11y";
import { RunStatusBadge, RunStatusPanel } from "../RunStatus";
import { AdvancedSettings } from "./AdvancedSettings";
import { Button } from "./button";
import { SkipToContentLink } from "./SkipToContentLink";

describe("WCAG automated smoke checks", () => {
    it("has no critical axe violations on the shared navigation primitives", async () => {
        const { container } = render(
            <>
                <SkipToContentLink />
                <main id="main-content">
                    <h1>Accessible page</h1>
                    <Button type="button">Continue</Button>
                </main>
            </>,
        );
        const result = await axe.run(container, {
            runOnly: {
                type: "rule",
                values: ["aria-roles", "button-name", "html-has-lang", "landmark-one-main", "link-name", "region"],
            },
        });
        expect(
            result.violations.filter((violation) => ["critical", "serious"].includes(violation.impact ?? "")),
        ).toEqual([]);
    });
});

function wrap(ui: React.ReactElement) {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false } },
    });
    return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

describe("a11y helpers", () => {
    it("labels run status with text, not color alone", () => {
        expect(runStatusAriaLabel("Completed")).toBe("Status: Completed");
        wrap(<RunStatusBadge status="failed" />);
        expect(screen.getByLabelText("Status: Failed")).toBeInTheDocument();
        expect(screen.getByText("Failed")).toBeInTheDocument();
    });
});

describe("SkipToContentLink", () => {
    it("targets main content and is focusable", async () => {
        const user = userEvent.setup();
        wrap(
            <>
                <SkipToContentLink />
                <main id="main-content">Page</main>
            </>,
        );
        const link = screen.getByRole("link", { name: "Skip to main content" });
        expect(link).toHaveAttribute("href", "#main-content");
        await user.tab();
        expect(link).toHaveFocus();
    });
});

describe("RunStatusPanel announcements", () => {
    it("exposes a live status region while a run is active", () => {
        wrap(<RunStatusPanel status="running" progress={42} title="Train run" />);
        const region = screen.getByRole("status");
        expect(region).toHaveAttribute("aria-live", "polite");
        expect(screen.getByLabelText(/Run progress 42 percent/i)).toBeInTheDocument();
    });
});

describe("AdvancedSettings ids", () => {
    it("uses unique accordion header/content ids", () => {
        wrap(
            <>
                <AdvancedSettings title="First">a</AdvancedSettings>
                <AdvancedSettings title="Second">b</AdvancedSettings>
            </>,
        );
        const headers = screen.getAllByRole("button");
        const ids = headers.map((el) => el.getAttribute("id"));
        expect(ids[0]).toBeTruthy();
        expect(ids[1]).toBeTruthy();
        expect(ids[0]).not.toBe(ids[1]);
    });
});
