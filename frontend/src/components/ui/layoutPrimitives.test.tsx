import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ActionBar, Inline, PageHeader, Stack } from "../PageLayout";
import { KeyValueList } from "../KeyValueList";
import { keyValueItemsFromRecord } from "../keyValueItems";
import { AdvancedSettings } from "./AdvancedSettings";

function wrap(ui: React.ReactElement) {
    return render(ui);
}

describe("PageHeader", () => {
    it("renders title, description, status, and action slots", async () => {
        const user = userEvent.setup();
        const onPrimary = vi.fn();
        const onOverflow = vi.fn();
        wrap(
            <PageHeader
                title="Documents"
                description="Manage documents"
                status={<span>Ready</span>}
                secondaryActions={<button type="button">Secondary</button>}
                primaryAction={
                    <button type="button" onClick={onPrimary}>
                        Primary
                    </button>
                }
                overflowItems={[{ id: "export", label: "Export", onClick: onOverflow }]}
            />,
        );

        expect(screen.getByRole("heading", { name: "Documents" })).toBeInTheDocument();
        expect(screen.getByText("Manage documents")).toBeInTheDocument();
        expect(screen.getByText("Ready")).toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Primary" }));
        expect(onPrimary).toHaveBeenCalled();
        const trigger = screen.getByRole("button", { name: "More actions" });
        trigger.focus();
        await user.keyboard("{ArrowDown}");
        expect(await screen.findByRole("menuitem", { name: "Export" })).toHaveFocus();
        await user.keyboard("{Enter}");
        expect(onOverflow).toHaveBeenCalled();
    });
});

describe("KeyValueList", () => {
    it("flattens shallow metrics and skips nested objects", () => {
        const items = keyValueItemsFromRecord({
            similarity_threshold: 0.74,
            n: 12,
            nested: { a: 1 },
        });
        expect(items).toEqual([
            {
                key: "similarity_threshold",
                label: "similarity threshold",
                value: "0.74",
                helpTermId: "similarity_threshold",
            },
            { key: "n", label: "n", value: "12", helpTermId: undefined },
        ]);
    });

    it("renders label/value pairs", () => {
        wrap(<KeyValueList items={[{ key: "confidence", label: "Confidence", value: "0.81" }]} />);
        expect(screen.getByText("Confidence")).toBeInTheDocument();
        expect(screen.getByText("0.81")).toBeInTheDocument();
    });
});

describe("AdvancedSettings", () => {
    it("exposes a collapsed advanced accordion", async () => {
        const user = userEvent.setup();
        wrap(
            <AdvancedSettings>
                <div>Secret options</div>
            </AdvancedSettings>,
        );
        expect(screen.getByText("Advanced settings")).toBeInTheDocument();
        expect(screen.getByText("Secret options")).not.toBeVisible();
        await user.click(screen.getByRole("button", { name: /Advanced settings/i }));
        expect(screen.getByText("Secret options")).toBeVisible();
    });
});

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
        expect(stack).toHaveClass("flex", "flex-col", "gap-3");
        expect(screen.getByText("Two").parentElement).toHaveClass(
            "flex",
            "flex-wrap",
            "items-start",
            "justify-between",
            "gap-2",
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
