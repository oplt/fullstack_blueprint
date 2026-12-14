import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";

import { MeetingSummary } from "./MeetingSummary";

it("shows persisted topics, risks and open questions", () => {
    render(
        <MeetingSummary
            meeting={{
                id: "meeting",
                title: "Planning",
                status: "ready",
                processing: { stage: "transcript_ready" },
                created_at: new Date().toISOString(),
                summary: "We discussed the launch.",
                topics: ["Launch"],
                risks: ["Blocked by review"],
                open_questions: ["Who approves?"],
            }}
        />,
    );
    expect(screen.getByText("Launch")).toBeInTheDocument();
    expect(screen.getByText("Blocked by review")).toBeInTheDocument();
    expect(screen.getByText("Who approves?")).toBeInTheDocument();
});
