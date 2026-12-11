import { describe, expect, it } from "vitest";
import { reconcileConfigDrafts } from "./settingsModel";

describe("admin settings model", () => {
    it("reconciles server updates without overwriting local edits", () => {
        expect(
            reconcileConfigDrafts(
                { SMTP_FROM: "edited@example.com", STORAGE_MAX_OBJECT_BYTES: "100" },
                { SMTP_FROM: "old@example.com", STORAGE_MAX_OBJECT_BYTES: "100" },
                { SMTP_FROM: "server@example.com", STORAGE_MAX_OBJECT_BYTES: "75", NEW_SETTING: "new" },
            ),
        ).toEqual({
            SMTP_FROM: "edited@example.com",
            STORAGE_MAX_OBJECT_BYTES: "75",
            NEW_SETTING: "new",
        });
    });
});
