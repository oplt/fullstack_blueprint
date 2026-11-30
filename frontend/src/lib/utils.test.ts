import { describe, expect, it } from "vitest";
import { cn } from "./utils";

describe("native class merging", () => {
    it("retains distinct typography size and foreground roles", () => {
        expect(cn("text-sm/5", "text-muted-foreground")).toBe("text-sm/5 text-muted-foreground");
        expect(cn("text-muted-foreground", "text-sm/5")).toBe("text-muted-foreground text-sm/5");
    });

    it("allows explicit overrides of typography and spacing", () => {
        expect(cn("text-sm/5", "text-xl/7")).toBe("text-xl/7");
        expect(cn("p-4", "p-6")).toBe("p-6");
        expect(cn("p-4", "p-0")).toBe("p-0");
    });

    it("keeps typography, semantic colors and contextual font weight distinct", () => {
        expect(cn("text-xs/4", "font-medium", "text-destructive-deep")).toBe(
            "text-xs/4 font-medium text-destructive-deep",
        );
    });
});
