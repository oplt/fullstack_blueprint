import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ConfigEntryEditor } from "./SettingEditors";

const verificationEntry = {
    key: "REQUIRE_EMAIL_VERIFICATION",
    value: "false",
    value_type: "boolean",
    description: "Require email verification.",
    requires_restart: true,
    is_custom: false,
    is_secret: false,
};

describe("ConfigEntryEditor", () => {
    it("renders email verification as a boolean button", async () => {
        const user = userEvent.setup();
        const onChange = vi.fn();

        render(<ConfigEntryEditor item={verificationEntry} value="false" onChange={onChange} />);

        const toggle = screen.getByRole("button", { name: "Disabled" });
        expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
        expect(toggle).toHaveAttribute("aria-pressed", "false");

        await user.click(toggle);
        expect(onChange).toHaveBeenCalledWith("true");
    });
});
