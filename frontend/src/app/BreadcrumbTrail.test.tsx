import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it } from "vitest";

import { BreadcrumbTrail } from "./AppLayout";

it("links breadcrumb stages and uses resource titles instead of ids", () => {
    render(
        <MemoryRouter initialEntries={["/meetings/meeting-uuid"]}>
            <BreadcrumbTrail
                crumbs={["meetings", "meeting-uuid"]}
                meetingTitle="Quarterly planning"
                workspaceLabel="Workspace"
                ariaLabel="Breadcrumb"
            />
        </MemoryRouter>,
    );

    expect(screen.getByRole("link", { name: "Meetings" })).toHaveAttribute("href", "/meetings");
    expect(screen.getByText("Quarterly planning")).toBeInTheDocument();
    expect(screen.queryByText("meeting-uuid")).not.toBeInTheDocument();
});
