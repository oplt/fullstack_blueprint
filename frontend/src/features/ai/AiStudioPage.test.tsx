import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AiStudioPage from "./AiStudioPage";
import { useAiStudioView } from "./useAiStudioView";

vi.mock("./useAiStudioView", () => ({ useAiStudioView: vi.fn() }));
vi.mock("./PromptLibraryPanel", () => ({ PromptLibraryPanel: () => <div>Prompt library panel</div> }));
vi.mock("./RetrievalDocumentsPanel", () => ({ RetrievalDocumentsPanel: () => <div>Retrieval documents panel</div> }));
vi.mock("./VersionBuilderPanel", () => ({ VersionBuilderPanel: () => <div>Version builder panel</div> }));
vi.mock("./RunPlaygroundPanel", () => ({ RunPlaygroundPanel: () => <div>Run playground panel</div> }));
vi.mock("./ReviewsEvaluationsPanel", () => ({
    ReviewsEvaluationsPanel: () => <div>Reviews and evaluations panel</div>,
}));

const model = {
    isLoading: false,
    isError: false,
    overview: {},
    error: null,
    refetch: vi.fn(),
    promptTemplates: [],
    documents: [],
    reviews: [],
    datasets: [],
};

function renderPage() {
    vi.mocked(useAiStudioView).mockReturnValue(model as unknown as ReturnType<typeof useAiStudioView>);
    return render(
        <MemoryRouter initialEntries={["/ai"]}>
            <AiStudioPage />
        </MemoryRouter>,
    );
}

describe("AI Studio panel tabs", () => {
    beforeEach(() => vi.clearAllMocks());

    it("renders each panel in its own tab", async () => {
        const user = userEvent.setup();
        renderPage();

        expect(screen.getByRole("tab", { name: "Prompts" })).toHaveAttribute("aria-selected", "true");
        expect(screen.getByText("Prompt library panel")).toBeVisible();

        await user.click(screen.getByRole("tab", { name: "Versions" }));
        expect(screen.getByText("Version builder panel")).toBeVisible();
        expect(screen.getByText("Prompt library panel")).not.toBeVisible();

        await user.click(screen.getByRole("tab", { name: "Run" }));
        expect(screen.getByText("Run playground panel")).toBeVisible();

        await user.click(screen.getByRole("tab", { name: "Evaluations" }));
        expect(screen.getByText("Reviews and evaluations panel")).toBeVisible();
    });

    it("shows the documents tab", () => {
        renderPage();
        expect(screen.getByRole("tab", { name: "Documents" })).toBeInTheDocument();
    });
});
