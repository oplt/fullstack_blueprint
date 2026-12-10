import { describe, expect, it } from "vitest";
import { CAPABILITY_IDS, capabilityAvailability } from "../lib/capabilities";
import { createApplicationConfiguration } from "./configuration";

describe("blueprint application configuration", () => {
    it("keeps capability identifiers stable", () => {
        expect(CAPABILITY_IDS).toContain("observability");
    });

    it("gates optional capabilities against server availability", () => {
        const configuration = createApplicationConfiguration();
        for (const capability of ["ai", "rag", "agent", "memory", "calendar", "notifications"] as const) {
            expect(capabilityAvailability(capability, configuration, { availableFeatures: [] }).available).toBe(false);
        }
        expect(
            capabilityAvailability("notifications", configuration, { availableFeatures: ["notifications"] }).available,
        ).toBe(true);
        expect(
            capabilityAvailability("ai", configuration, { availableFeatures: ["ai"] }).available,
        ).toBe(true);
    });

    it("respects disabled runtime feature flags", () => {
        const configuration = createApplicationConfiguration();
        expect(
            capabilityAvailability("dashboard", configuration, { featureFlags: { beta_dashboard: false } }).reasons,
        ).toContain("runtime feature flag beta_dashboard is disabled");
    });
});
