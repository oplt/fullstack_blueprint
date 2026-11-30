import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ActionBar, Inline, Stack } from "./PageLayout";

describe("layout primitives", () => {
    it("composes vertical and horizontal structure with semantic spacing classes", () => {
        render(
            <Stack gap="sm" className="custom-stack">
                <Inline gap="xs" justify="between" align="start">
                    <span>One</span>
                    <span>Two</span>
                </Inline>
                <ActionBar align="between">
                    <button type="button">Cancel</button>
                    <button type="button">Save</button>
                </ActionBar>
            </Stack>,
        );
        const stack = screen.getByText("One").closest(".custom-stack");
        expect(stack).toHaveClass("flex", "flex-col", "gap-ui-sm");
        expect(screen.getByText("Two").parentElement).toHaveClass(
            "flex",
            "flex-wrap",
            "items-start",
            "justify-between",
            "gap-ui-xs",
        );
        expect(screen.getByRole("button", { name: "Save" }).parentElement).toHaveClass("justify-between");
    });

    it("supports section semantics for stacks", () => {
        render(
            <Stack as="section" gap="xs">
                <p>Section content</p>
            </Stack>,
        );
        expect(screen.getByText("Section content").closest("section")).toBeInTheDocument();
    });
});
