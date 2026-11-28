import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { MarkdownRenderer } from "./MarkdownRenderer";

describe("MarkdownRenderer", () => {
    it("renders lists, inline code, bold and safe links", () => {
        render(
            <MarkdownRenderer
                content={"- first\n- second\n\nRun `npm test` and see **results** at [docs](https://example.com)."}
            />,
        );
        expect(screen.getByRole("list").tagName).toBe("UL");
        expect(screen.getByText("first")).toBeInTheDocument();
        expect(screen.getByText("npm test").tagName).toBe("CODE");
        expect(screen.getByText("results").tagName).toBe("STRONG");
        expect(screen.getByRole("link", { name: "docs" })).toHaveAttribute("href", "https://example.com/");
    });

    it("blocks raw HTML and unsafe link schemes", () => {
        render(
            <MarkdownRenderer
                content={"<script>alert(1)</script> and [bad](javascript:alert(1)) and [ok](https://example.com)"}
            />,
        );
        expect(screen.queryByText("alert(1)")).toBeNull();
        expect(screen.queryByRole("link", { name: "bad" })).toBeNull();
        expect(screen.getByRole("link", { name: "ok" })).toHaveAttribute("href", "https://example.com/");
    });
});
