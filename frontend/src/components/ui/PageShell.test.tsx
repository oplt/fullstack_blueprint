import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { layoutContentClass, layoutVariantForPath } from "../../app/layoutVariants";
import { PageShell, PageToolbar } from "../PageLayout";
describe("PageShell width and app layout gutters", () => {
    it("preserves explicit content widths", () => {
        const { container, rerender } = render(<PageShell>Default content</PageShell>);
        const content = container.querySelector('[data-slot="page-content"]');
        expect(content).toHaveAttribute("data-width", "default");
        rerender(<PageShell width="wide">Wide content</PageShell>);
        expect(content).toHaveAttribute("data-width", "wide");
        rerender(<PageShell width="full">Full content</PageShell>);
        expect(content).toHaveAttribute("data-width", "full");
    });
    it("maps layout variants to distinct content geometry", () => {
        expect(layoutContentClass("saas-dashboard")).toBe("w-full min-w-0 px-3 py-3 sm:px-6 sm:py-4");
        expect(layoutContentClass("settings")).toBe("w-full min-w-0 max-w-readable px-3 py-3 sm:px-6 sm:py-4");
        expect(layoutContentClass("split-panel-workspace")).toBe("w-full min-w-0 max-w-none px-3 py-3 sm:px-6 sm:py-4");
        expect(layoutContentClass("full-width-workspace")).toBe("w-full min-w-0 max-w-none px-3 py-3 sm:px-6 sm:py-4");
        expect(layoutContentClass("ai-conversation")).toBe("flex h-full min-h-0 flex-col px-0");
    });

    it("keeps the AI studio inside the standard page gutters", () => {
        expect(layoutVariantForPath("/ai")).toBe("saas-dashboard");
        expect(layoutContentClass(layoutVariantForPath("/ai/conversations"))).toBe(
            "w-full min-w-0 px-3 py-3 sm:px-6 sm:py-4",
        );
    });

    it("provides a shared responsive page toolbar surface", () => {
        const { container } = render(
            <PageShell>
                <PageToolbar aria-label="Page actions">Actions</PageToolbar>
            </PageShell>,
        );

        expect(container.querySelector('[data-slot="page-toolbar"]')).toHaveAttribute("aria-label", "Page actions");
    });
});
