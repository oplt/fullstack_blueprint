import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { MeetingRecorder } from "./MeetingRecorder";

const mocks = vi.hoisted(() => ({
    start: vi.fn(),
    recover: vi.fn(async () => true),
    abort: vi.fn(),
}));

vi.mock("@/features/identity/authContext", () => ({
    useAuth: () => ({ currentUser: { id: "user-1" } }),
}));
vi.mock("./useMeetingRecorder", () => ({
    useMeetingRecorder: () => ({
        waveformRef: { current: null },
        statusLabel: "idle",
        formattedDuration: "00:00:00",
        error: "",
        recording: false,
        hasReservation: true,
        busy: false,
        audioReady: false,
        recoveries: [{ id: "capture-1", createdAt: Date.now(), elapsedMs: 1_000 }],
        recoveryError: "",
        recover: mocks.recover,
        discardRecovery: vi.fn(),
        start: mocks.start,
        stop: vi.fn(),
        abort: mocks.abort,
        retryUpload: vi.fn(),
    }),
}));

beforeEach(() => vi.clearAllMocks());

it("requires explicit recovery consent for an existing server reservation", async () => {
    render(<MeetingRecorder meetingId="meeting-1" recordingId="recording-1" />);

    expect(screen.getByRole("button", { name: "Recording already reserved" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Cancel recording" })).toBeEnabled();
    const recover = screen.getByRole("button", { name: "Recover" });
    expect(recover).toBeDisabled();

    fireEvent.click(screen.getByRole("checkbox"));
    expect(recover).toBeEnabled();
    fireEvent.click(recover);
    await waitFor(() => expect(mocks.recover).toHaveBeenCalledWith("capture-1"));
    expect(mocks.start).not.toHaveBeenCalled();
});
