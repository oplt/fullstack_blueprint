import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { layoutContentClass } from "../../app/layoutVariants";
import { PageShell, PageToolbar } from "../PageLayout";
describe("PageShell width and app layout gutters", () => {
    it("preserves explicit content widths", () => {
        const { container, rerender } = render(<PageShell>Default content</PageShell>);
        const content = container.querySelector(".page-shell__content");
        expect(content).toHaveAttribute("data-width", "default");
        rerender(<PageShell width="wide">Wide content</PageShell>);
        expect(content).toHaveAttribute("data-width", "wide");
        rerender(<PageShell width="full">Full content</PageShell>);
        expect(content).toHaveAttribute("data-width", "full");
    });
    it("maps layout variants to distinct content geometry", () => {
        expect(layoutContentClass("saas-dashboard")).toBe("ui-layout-content");
        expect(layoutContentClass("settings")).toBe("ui-layout-content ui-layout-content--settings");
        expect(layoutContentClass("split-panel-workspace")).toBe("ui-layout-content ui-layout-content--full");
        expect(layoutContentClass("full-width-workspace")).toBe("ui-layout-content ui-layout-content--full");
        expect(layoutContentClass("ai-conversation")).toBe("ui-layout-content ui-layout-content--conversation");
    });

    it("provides a shared responsive page toolbar surface", () => {
        const { container } = render(
            <PageShell>
                <PageToolbar aria-label="Page actions">Actions</PageToolbar>
            </PageShell>,
        );

        expect(container.querySelector(".ui-page-toolbar")).toHaveAttribute("aria-label", "Page actions");
    });
});
