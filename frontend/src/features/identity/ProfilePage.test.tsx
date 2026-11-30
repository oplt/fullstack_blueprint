import { render, screen } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ProfilePage from "./ProfilePage";
import { useProfileView } from "./useProfileView";

vi.mock("../../app/SettingsTabs", () => ({ SettingsTabs: () => null }));
vi.mock("../platform/hooks", () => ({
    usePlatformMetadata: vi.fn(() => ({ data: { available_features: ["messaging", "notifications"] } })),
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

    it("does not render messaging in profile settings", () => {
        render(
            <MemoryRouter initialEntries={["/profile"]}>
                <ProfilePage />
            </MemoryRouter>,
        );

        expect(screen.queryByRole("tab", { name: "Messaging" })).not.toBeInTheDocument();
        expect(screen.queryByText("Messaging settings")).not.toBeInTheDocument();
    });

    it("shows notifications as a profile settings tab without changing pages", async () => {
        render(
            <MemoryRouter initialEntries={["/profile?tab=notifications"]}>
                <ProfilePage />
                <LocationProbe />
            </MemoryRouter>,
        );

        expect(await screen.findByText("Notifications settings")).toBeInTheDocument();
        expect(screen.getByTestId("location")).toHaveTextContent("/profile");
    });
});
