import { describe, expect, it } from "vitest";

import { ADMIN_ROUTES, AI_LEGACY_REDIRECTS, ROUTES, projectPath } from "./routes";

describe("route contract", () => {
    it("keeps canonical paths and safely builds project deep links", () => {
        expect(ROUTES.dashboard).toBe("/dashboard");
        expect(ROUTES.admin).toBe("/admin");
        expect(ROUTES.adminIntegrations).toBe("/admin/integrations");
        expect(ROUTES.integrations).toBe("/integrations");
        expect(ROUTES.observability).toBe("/admin/observability");
        expect(ROUTES.observabilityLegacy).toBe("/observability");
        expect(projectPath("project/one")).toBe("/projects/project%2Fone");
        expect(projectPath("  ")).toBe(ROUTES.projects);
        expect(ROUTES.aiModels).toBe("/ai/models");
        expect(ROUTES.aiKnowledge).toBe("/ai/rag");
        expect(ROUTES.aiMemory).toBe("/ai/memory");
        expect(ROUTES.aiAgents).toBe("/ai/agents");
        expect(AI_LEGACY_REDIRECTS).toEqual([
            { from: "/rag", to: "/ai/rag" },
            { from: "/memory", to: "/ai/memory" },
            { from: "/agent", to: "/ai/agents" },
        ]);
        expect(ADMIN_ROUTES).toEqual([
            ROUTES.admin,
            ROUTES.adminUsers,
            ROUTES.adminSettings,
            ROUTES.adminIntegrations,
            ROUTES.observability,
        ]);
    });
});
