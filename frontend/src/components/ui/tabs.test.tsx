import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Tabs, TabsList, TabsPanel, TabsTrigger } from "./tabs";

describe("Tabs orientation", () => {
    it("forwards vertical orientation to Base UI", () => {
        render(
            <Tabs orientation="vertical" defaultValue="one">
                <TabsList>
                    <TabsTrigger value="one">One</TabsTrigger>
                </TabsList>
                <TabsPanel value="one">Content</TabsPanel>
            </Tabs>,
        );

        expect(screen.getByRole("tablist").closest('[data-slot="tabs"]')).toHaveAttribute(
            "data-orientation",
            "vertical",
        );
        expect(screen.getByRole("tablist")).toHaveAttribute("aria-orientation", "vertical");
    });

    it("wraps line tab lists in the shared scroll strip", () => {
        render(
            <Tabs defaultValue="one">
                <TabsList variant="line">
                    <TabsTrigger value="one">One</TabsTrigger>
                    <TabsTrigger value="two">Two</TabsTrigger>
                </TabsList>
                <TabsPanel value="one">Content</TabsPanel>
            </Tabs>,
        );

        const list = screen.getByRole("tablist");
        const strip = list.closest('[data-slot="tabs-strip"]');
        expect(strip).toHaveClass("overflow-x-auto");
        expect(strip).toHaveClass("overflow-y-hidden");
        expect(strip).toHaveClass("[scrollbar-width:none]");
        expect(strip).toHaveClass("[&::-webkit-scrollbar]:hidden");
        expect(list).not.toHaveClass("overflow-x-auto");
        expect(screen.getByRole("tab", { name: "One" })).toHaveClass("whitespace-nowrap");
    });

    it("keeps pill tab lists outside the scroll strip", () => {
        render(
            <Tabs defaultValue="one">
                <TabsList>
                    <TabsTrigger value="one">One</TabsTrigger>
                </TabsList>
                <TabsPanel value="one">Content</TabsPanel>
            </Tabs>,
        );

        expect(screen.getByRole("tablist").closest('[data-slot="tabs-strip"]')).toBeNull();
    });
});
