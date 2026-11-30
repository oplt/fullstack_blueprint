import { useState } from "react";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { RetrievalDocumentsPanel } from "./RetrievalDocumentsPanel";
import { VersionBuilderPanel } from "./VersionBuilderPanel";
import type { AiStudioModel } from "./useAiStudioView";

const template = {
    id: "tpl-1",
    key: "summary",
    name: "Summary prompt",
    description: null,
    is_active: true,
    active_version_id: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
};

const document = {
    id: "doc-1",
    title: "Return policy",
    description: null,
    filename: "return-policy.md",
    content_type: "text/markdown",
    ingestion_status: "indexed",
    chunk_count: 4,
    size_bytes: 1024,
    metadata: {},
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
};

const versionForm = {
    provider_key: "local",
    model_name: "local-heuristic",
    system_prompt: "",
    user_prompt_template: "{{task}}",
    variable_names: "task",
    response_format: "text" as const,
    temperature: "0.2",
    rollout_percentage: "100",
    is_published: true,
    input_cost_per_million: "0",
    output_cost_per_million: "0",
};

function createModel(overrides: Record<string, unknown> = {}): AiStudioModel {
    return {
        selectedTemplateId: "tpl-1",
        setSelectedTemplateId: vi.fn(),
        promptTemplates: [template],
        versionForm,
        setVersionForm: vi.fn(),
        providers: [{ key: "local", label: "Local provider", supports_generation: true, supports_embeddings: true }],
        createVersionMutation: { isPending: false, mutate: vi.fn() },
        parseVariableDefinitions: vi.fn(() => []),
        versionsLoading: false,
        versionsIsError: false,
        versionsError: null,
        refetchVersions: vi.fn(),
        selectedTemplateVersions: [],
        activateVersionMutation: { isPending: false, mutate: vi.fn() },
        publishVersionMutation: { isPending: false, mutate: vi.fn() },
        notify: vi.fn(),
        textDocumentForm: { title: "", description: "", content: "", content_type: "text/plain" },
        setTextDocumentForm: vi.fn(),
        createTextDocumentMutation: { isPending: false, mutate: vi.fn() },
        uploadDocumentMutation: { isPending: false, mutate: vi.fn() },
        uploadDescription: "",
        setUploadDescription: vi.fn(),
        documents: [document],
        ...overrides,
    } as unknown as AiStudioModel;
}

function VersionHarness() {
    const [form, setForm] = useState(versionForm);
    return <VersionBuilderPanel m={createModel({ versionForm: form, setVersionForm: setForm })} />;
}

describe("AI Studio panels", () => {
    it("uses canonical option values for template, provider and response format selects", () => {
        render(<VersionBuilderPanel m={createModel()} />);

        expect(screen.getByRole("combobox", { name: "Selected template" })).toHaveValue("tpl-1");
        expect(screen.getByRole("option", { name: "Summary prompt" })).toHaveValue("tpl-1");
        expect(screen.getByRole("combobox", { name: "Provider" })).toHaveValue("local");
        expect(screen.getByRole("option", { name: "Local provider" })).toHaveValue("local");
        expect(screen.getByRole("combobox", { name: "Response format" })).toHaveValue("text");
    });

    it("preserves advanced configuration values when the section is collapsed", async () => {
        const user = userEvent.setup();
        render(<VersionHarness />);

        expect(screen.getByText("Publish immediately")).not.toBeVisible();
        await user.click(screen.getByRole("button", { name: "Advanced configuration" }));

        const temperature = screen.getByLabelText("Temperature");
        expect(temperature).toBeVisible();
        await user.clear(temperature);
        await user.type(temperature, "1.5");

        await user.click(screen.getByRole("button", { name: "Advanced configuration" }));
        expect(temperature).not.toBeVisible();

        await user.click(screen.getByRole("button", { name: "Advanced configuration" }));
        expect(screen.getByLabelText("Temperature")).toHaveValue(1.5);
    });

    it("keeps document creation and upload in separate expandable sections", () => {
        render(<RetrievalDocumentsPanel m={createModel()} />);

        expect(screen.getByRole("heading", { name: "Document overview" })).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Add text document" })).toHaveAttribute("aria-expanded", "false");
        expect(screen.getByRole("button", { name: "Upload a file" })).toHaveAttribute("aria-expanded", "false");
        expect(screen.getByText("Return policy")).toBeInTheDocument();
    });
});
