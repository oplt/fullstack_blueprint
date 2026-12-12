import { describe, expect, it } from "vitest";

import { createApplicationConfiguration } from "../configuration";
import { ROUTES } from "../routes";
import { getVisibleSectionTabs } from "./sections";

function paths(section: "settings" | "administration", isAdmin: boolean, features: string[]) {
    return getVisibleSectionTabs(section, {
        isAdmin,
        configuration: createApplicationConfiguration(),
        server: { availableFeatures: features },
    }).map((tab) => tab.path);
}

describe("section navigation", () => {
    it("keeps notifications inside the profile settings tabs", () => {
        expect(paths("settings", false, [])).toEqual([ROUTES.profile]);
        expect(paths("settings", false, ["notifications"])).toEqual([ROUTES.profile, ROUTES.profile]);
    });

    it("shows administration tabs only to administrators", () => {
        expect(paths("administration", false, ["observability"])).toEqual([]);
        expect(paths("administration", true, ["admin_api", "settings_api", "integrations", "observability"])).toEqual([
            ROUTES.adminUsers,
            ROUTES.adminSettings,
            ROUTES.adminIntegrations,
            ROUTES.observability,
        ]);
    });

    it("gates observability on its capability", () => {
        expect(paths("administration", true, [])).not.toContain(ROUTES.observability);
        expect(paths("administration", true, ["observability"])).toEqual([ROUTES.observability]);
    });
});
