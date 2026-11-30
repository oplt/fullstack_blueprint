import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ProfilePage from "./ProfilePage";
import { useProfileView } from "./useProfileView";

vi.mock("../../app/SettingsTabs", () => ({ SettingsTabs: () => null }));
vi.mock("../platform/hooks", () => ({
    usePlatformMetadata: vi.fn(() => ({ data: { available_features: ["messaging", "notifications"] } })),
}));
vi.mock("../messaging", () => ({
    MessagingSettings: () => <div>Messaging settings</div>,
}));
vi.mock("../notifications/NotificationsPage", () => ({
    NotificationsContent: () => <div>Notifications settings</div>,
}));
vi.mock("./ProfileSections", () => ({
    AccountSection: () => <div>Account section</div>,
    MfaSection: () => <div>MFA section</div>,
    PasswordSection: () => <div>Password section</div>,
    ProfileSummary: () => <div>Profile summary</div>,
    PublicProfileSection: () => <div>Public profile section</div>,
    SessionsSection: () => <div>Sessions section</div>,
}));
vi.mock("./useProfileView", () => ({ useProfileView: vi.fn() }));

function LocationProbe() {
    return <output data-testid="location">{useLocation().pathname}</output>;
}

describe("ProfilePage", () => {
    beforeEach(() => {
        vi.mocked(useProfileView).mockReturnValue({
            userQuery: { isLoading: false, isError: false, data: { id: "user-1" } },
            profileQuery: { isLoading: false, isError: false, data: {} },
        } as ReturnType<typeof useProfileView>);
    });

    it("shows messaging as a profile settings tab", async () => {
        const user = userEvent.setup();

        render(
            <MemoryRouter initialEntries={["/profile"]}>
                <ProfilePage />
            </MemoryRouter>,
        );

        const messagingTab = screen.getByRole("tab", { name: "Messaging" });
        expect(messagingTab).toBeInTheDocument();

        await user.click(messagingTab);

        expect(await screen.findByText("Messaging settings")).toBeInTheDocument();
    });

    it("shows notifications as a profile settings tab without changing pages", async () => {
        const user = userEvent.setup();

        render(
            <MemoryRouter initialEntries={["/profile"]}>
                <ProfilePage />
                <LocationProbe />
            </MemoryRouter>,
        );

        await user.click(screen.getByRole("tab", { name: "Notifications" }));

        expect(await screen.findByText("Notifications settings")).toBeInTheDocument();
        expect(screen.getByTestId("location")).toHaveTextContent("/profile");
    });
});
