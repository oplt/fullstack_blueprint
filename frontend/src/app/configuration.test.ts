import { describe, expect, it } from "vitest";
import { createApplicationConfiguration } from "./configuration";

describe("application configuration", () => {
    it("uses defaults and accepts branding overrides", () => {
        expect(createApplicationConfiguration().appName).toBe("Fullstack Blueprint");
        expect(createApplicationConfiguration({ appName: "Example", branding: { logo: "/logo.svg" } })).toMatchObject({
            appName: "Example",
            branding: { logo: "/logo.svg" },
        });
    });
});
