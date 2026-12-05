import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, expect, it, vi } from "vitest";
import { messagingApi } from "@/api/messaging";
import { AiReadiness } from "./AiReadiness";

vi.mock("@/api/messaging", () => ({
    messagingApi: { readiness: vi.fn(), testReadiness: vi.fn() },
}));

function show() {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={client}>
            <AiReadiness userId="owner" />
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(messagingApi.readiness).mockResolvedValue([]);
    vi.mocked(messagingApi.testReadiness).mockResolvedValue(true);
});

it("labels static checks as configured rather than live-ready", async () => {
    show();
    expect(await screen.findByText("Assistant configured")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /test assistant from api/i })).toBeEnabled();
});

it("shows a session-only failure when the explicit probe fails", async () => {
    const user = userEvent.setup();
    vi.mocked(messagingApi.testReadiness).mockRejectedValue(new Error("unreachable"));
    show();
    await user.click(await screen.findByRole("button", { name: /test assistant from api/i }));

    expect(await screen.findByText(/test failed in this session/i)).toBeInTheDocument();
    expect(screen.getByText(/session-only/i)).toBeInTheDocument();
});

it("shows success and timestamp after a valid probe", async () => {
    const user = userEvent.setup();
    show();
    await user.click(await screen.findByRole("button", { name: /test assistant from api/i }));

    expect(await screen.findByText(/local inference succeeded in this session/i)).toBeInTheDocument();
    expect(screen.getByText(/tested at/i)).toBeInTheDocument();
});

it("rejects marker-prefix output as a failed readiness signal", async () => {
    const user = userEvent.setup();
    vi.mocked(messagingApi.testReadiness).mockResolvedValue(false);
    show();
    await user.click(await screen.findByRole("button", { name: /test assistant from api/i }));

    expect(await screen.findByText(/without the exact bounded readiness marker/i)).toBeInTheDocument();
});

it("offers a retry when the readiness query fails", async () => {
    const user = userEvent.setup();
    vi.mocked(messagingApi.readiness).mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce([]);
    show();
    const retry = await screen.findByRole("button", { name: /retry assistant check/i });
    await user.click(retry);
    await waitFor(() => expect(screen.getByText("Assistant configured")).toBeInTheDocument());
});
