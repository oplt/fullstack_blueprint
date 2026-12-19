import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ConfirmDeleteDocument, RagDocumentsPanel } from "./RagDocumentsPanel";
import type { useRagWorkspace } from "./useRagWorkspace";

describe("ConfirmDeleteDocument", () => {
    it("requires confirmation and lets the user cancel without deleting", async () => {
        const user = userEvent.setup();
        const onConfirm = vi.fn();
        render(<ConfirmDeleteDocument disabled={false} onConfirm={onConfirm} />);

        await user.click(screen.getByRole("button", { name: "Delete" }));
        expect(screen.getByRole("alertdialog", { name: "Delete this RAG document?" })).toBeVisible();
        expect(screen.getByText("This action cannot be undone.")).toBeVisible();

        await user.click(screen.getByRole("button", { name: "Cancel" }));
        expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
        expect(onConfirm).not.toHaveBeenCalled();
    });

    it("confirms deletion only after the destructive action is selected", async () => {
        const user = userEvent.setup();
        const onConfirm = vi.fn();
        render(<ConfirmDeleteDocument disabled={false} onConfirm={onConfirm} />);

        await user.click(screen.getByRole("button", { name: "Delete" }));
        await user.click(screen.getByRole("button", { name: "Delete document" }));

        expect(onConfirm).toHaveBeenCalledOnce();
        expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    });
});

it("retries the failed job's document when another document is selected", async () => {
    const user = userEvent.setup();
    const index = vi.fn();
    const workspace = {
        selectedDocumentId: "selected-doc",
        projectId: "",
        uploadMutation: { isPending: false },
        documentsQuery: { isError: false, isLoading: false, data: { items: [], total: 0 } },
        documents: [],
        trackedJobs: [
            {
                id: "job-1",
                document_id: "failed-doc",
                user_id: "user",
                project_id: null,
                status: "failed",
                error_message: "Indexing failed",
                started_at: null,
                finished_at: null,
                created_at: new Date().toISOString(),
            },
        ],
        indexMutation: { isPending: false, mutate: index },
        deleteMutation: { isPending: false },
        docOffset: 0,
        setDocOffset: vi.fn(),
        selectDocument: vi.fn(),
    };
    render(
        <RagDocumentsPanel
            workspace={workspace as unknown as ReturnType<typeof useRagWorkspace>}
            fileInputRef={{ current: null }}
            onTabChange={vi.fn()}
        />,
    );
    await user.click(screen.getByRole("button", { name: "Re-index" }));
    expect(index).toHaveBeenCalledWith("failed-doc");
});
