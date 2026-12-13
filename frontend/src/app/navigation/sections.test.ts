import { describe, expect, it } from "vitest";
import { ROUTES } from "../routes";
import { getVisibleSectionTabs } from "./sections";

const paths = (section: "settings" | "administration", isAdmin: boolean) =>
    getVisibleSectionTabs(section, isAdmin).map((tab) => tab.path);

describe("section navigation", () => {
    it("shows all settings tabs to regular users", () => {
        expect(paths("settings", false)).toEqual([ROUTES.profile, ROUTES.profile]);
    });

    it("shows administration only to administrators", () => {
        expect(paths("administration", false)).toEqual([]);
        expect(paths("administration", true)).toEqual([
            ROUTES.adminUsers,
            ROUTES.adminSettings,
            ROUTES.adminIntegrations,
            ROUTES.observability,
        ]);
    });
});
