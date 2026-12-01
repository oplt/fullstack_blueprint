import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { getPlatformConfig } from "@/features/platform/api";
import { listAdminEmailTemplates } from "@/features/notifications/emailTemplatesApi";
import { listAdminFeatureFlags } from "./featureFlagsApi";
import { listAdminPlans } from "@/features/billing/api";
import AdminPlatformPage from "./AdminPlatformPage";

vi.mock("@/features/platform/api", () => ({ getPlatformConfig: vi.fn() }));
vi.mock("@/features/notifications/emailTemplatesApi", () => ({ listAdminEmailTemplates: vi.fn() }));
vi.mock("./featureFlagsApi", () => ({ listAdminFeatureFlags: vi.fn() }));
vi.mock("@/features/billing/api", () => ({ listAdminPlans: vi.fn() }));
vi.mock("./usePlatformAdminContent", () => ({
    usePlatformAdminContent: () => ({
        configDraft: { module_states: {} },
    }),
}));
vi.mock("./CloneConfigSection", () => ({ CloneConfigSection: () => <div>Configuration panel</div> }));
vi.mock("./PlansSection", () => ({ PlansSection: () => <div>Plans panel</div> }));
vi.mock("./FlagsSection", () => ({ FlagsSection: () => <div>Feature flags panel</div> }));
vi.mock("./TemplatesSection", () => ({ TemplatesSection: () => <div>Email templates panel</div> }));

function renderPage() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <MemoryRouter initialEntries={["/admin/platform"]}>
                <AdminPlatformPage />
            </MemoryRouter>
        </QueryClientProvider>,
    );
}

describe("AdminPlatformPage", () => {
    beforeEach(() => {
        vi.mocked(getPlatformConfig).mockResolvedValue({} as Awaited<ReturnType<typeof getPlatformConfig>>);
        vi.mocked(listAdminPlans).mockResolvedValue([]);
        vi.mocked(listAdminFeatureFlags).mockResolvedValue([]);
        vi.mocked(listAdminEmailTemplates).mockResolvedValue([]);
    });

    it("keeps the platform metrics in one row above the tabs", async () => {
        renderPage();

        const grid = (await screen.findByText("Enabled modules")).closest("[data-columns]");
        expect(grid).toHaveClass("@min-[640px]/page-content:grid-cols-4");
        expect(within(grid as HTMLElement).getByText("Subscription plans")).toBeInTheDocument();
        expect(within(grid as HTMLElement).getByText("Feature flags")).toBeInTheDocument();
        expect(within(grid as HTMLElement).getByText("Email templates")).toBeInTheDocument();
    });

    it("renders platform administration sections as tabs", async () => {
        const user = userEvent.setup();
        renderPage();

        expect(await screen.findByRole("tab", { name: "Configuration" })).toHaveAttribute("aria-selected", "true");
        expect(await screen.findByText("Configuration panel")).toBeVisible();

        await user.click(screen.getByRole("tab", { name: "Plans" }));
        expect(screen.getByText("Plans panel")).toBeVisible();

        await user.click(screen.getByRole("tab", { name: "Feature flags" }));
        expect(screen.getByText("Feature flags panel")).toBeVisible();

        await user.click(screen.getByRole("tab", { name: "Email templates" }));
        expect(screen.getByText("Email templates panel")).toBeVisible();
    });
});
