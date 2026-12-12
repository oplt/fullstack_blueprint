import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { FormGrid } from "./FormGrid";
import { WorkspaceSplit } from "./WorkspaceSplit";
import { MetricGrid } from "../Metrics";
import { ResponsiveCardGrid } from "../Section";

function wrap(ui: React.ReactElement) {
    return render(ui);
}

describe("FormGrid", () => {
    it("renders children in a grid without forcing fixed min widths", () => {
        const { container } = wrap(
            <FormGrid columns="4-4-4">
                <div>A</div>
                <div>B</div>
                <div>C</div>
            </FormGrid>,
        );
        expect(container.textContent).toContain("ABC");
        const grid = container.firstElementChild as HTMLElement;
        expect(grid).toHaveClass("grid");
        expect(grid).toHaveAttribute("data-columns", "4-4-4");
    });
});

describe("WorkspaceSplit", () => {
    it("renders main content and applies the selected side breakpoint", () => {
        const { container } = wrap(
            <WorkspaceSplit main={<div>Main workspace</div>} side={<div>Inspector</div>} ratio="8-4" sideFrom="md" />,
        );
        expect(screen.getByText("Main workspace")).toBeInTheDocument();
        expect(screen.getByText("Inspector")).toBeInTheDocument();
        expect(screen.queryByRole("main")).not.toBeInTheDocument();
        expect(screen.getByRole("complementary")).toBeInTheDocument();
        expect(container.firstElementChild).toHaveAttribute("data-side-from", "md");
        expect(container.firstElementChild).toHaveClass(
            "@min-[640px]/page-content:[grid-template-columns:minmax(0,2fr)_minmax(280px,1fr)]",
        );
    });
});

describe("MetricGrid", () => {
    it("uses responsive card grid for KPI rows", () => {
        const { container } = wrap(
            <MetricGrid>
                <div>1</div>
                <div>2</div>
                <div>3</div>
                <div>4</div>
            </MetricGrid>,
        );
        expect(container.textContent).toBe("1234");
        expect(container.firstElementChild).toHaveClass("grid");
        expect(container.firstElementChild).toHaveAttribute("data-columns", "4");
    });
});

describe("ResponsiveCardGrid", () => {
    it("applies the selected column count at container breakpoints", () => {
        const { container } = wrap(
            <ResponsiveCardGrid columns={3}>
                <div>A</div>
                <div>B</div>
                <div>C</div>
            </ResponsiveCardGrid>,
        );
        expect(container.firstElementChild).toHaveAttribute("data-columns", "3");
        expect(container.firstElementChild).toHaveClass("grid-cols-1");
        expect(container.firstElementChild).toHaveClass("@min-[960px]/page-content:grid-cols-3");
    });
});
