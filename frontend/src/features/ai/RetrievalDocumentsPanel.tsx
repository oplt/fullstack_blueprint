import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { FileUploader } from "@/components/ui/FileUploader";
import { FormField } from "@/components/ui/form-field";
import { FormGrid } from "@/components/ui/FormGrid";
import { FileText } from "lucide-react";
import { EmptyState } from "../../components/Feedback";
import { ActionBar, Stack } from "../../components/PageLayout";
import { SectionCard } from "../../components/Section";
import { AdvancedSettings } from "../../components/ui/AdvancedSettings";
import { formatDateTime } from "@/lib/formatters";
import type { AiStudioModel } from "./useAiStudioView";

export function RetrievalDocumentsPanel({ m }: { m: AiStudioModel }) {
    const {
        textDocumentForm,
        setTextDocumentForm,
        createTextDocumentMutation,
        uploadDocumentMutation,
        uploadDescription,
        setUploadDescription,
        documents,
    } = m;
    const [uploadFiles, setUploadFiles] = useState<File[]>([]);
    const selectedFile = uploadFiles[0];

    const handleUpload = () => {
        if (!selectedFile) return;
        uploadDocumentMutation.mutate(
            { file: selectedFile, description: uploadDescription || undefined },
            { onSuccess: () => setUploadFiles([]) },
        );
    };

    return (
        <SectionCard
            title="Retrieval documents"
            description="Ingest source files or direct text, then use them as retrieval context in prompt runs."
        >
            <Stack gap="md">
                <section className="flex min-w-0 flex-col gap-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                        <h3 className="text-base/6 font-semibold">Document overview</h3>
                        <Badge variant="secondary">{documents.length}</Badge>
                    </div>
                    {documents.length > 0 ? (
                        <div className="flex max-h-96 flex-col gap-2 overflow-y-auto pr-1">
                            {documents.map((document) => (
                                <div
                                    key={document.id}
                                    className="flex min-w-0 flex-col gap-1 rounded-md border border-border bg-card p-3"
                                >
                                    <p className="break-words text-sm/5 font-medium">{document.title}</p>
                                    <p className="break-words text-sm text-muted-foreground">
                                        {document.chunk_count} chunks • {document.content_type} •{" "}
                                        {formatDateTime(document.updated_at)}
                                    </p>
                                </div>
                            ))}
                        </div>
                    ) : (
                        <EmptyState
                            icon={<FileText />}
                            title="No documents indexed"
                            description="Add a text document or upload a file to power retrieval-augmented runs."
                        />
                    )}
                </section>

                <AdvancedSettings title="Add text document">
                    <Stack gap="sm" className="pt-2">
                        <FormGrid columns="2">
                            <FormField
                                label="Document title"
                                value={textDocumentForm.title}
                                onChange={(event) =>
                                    setTextDocumentForm((current) => ({
                                        ...current,
                                        title: event.currentTarget.value,
                                    }))
                                }
                            />
                            <FormField
                                label="Description"
                                value={textDocumentForm.description}
                                onChange={(event) =>
                                    setTextDocumentForm((current) => ({
                                        ...current,
                                        description: event.currentTarget.value,
                                    }))
                                }
                            />
                        </FormGrid>
                        <FormField
                            label="Document content"
                            value={textDocumentForm.content}
                            onChange={(event) =>
                                setTextDocumentForm((current) => ({
                                    ...current,
                                    content: event.currentTarget.value,
                                }))
                            }
                            as="textarea"
                            rows={6}
                        />
                        <ActionBar align="start">
                            <Button
                                variant="outline"
                                disabled={
                                    createTextDocumentMutation.isPending ||
                                    !textDocumentForm.title.trim() ||
                                    !textDocumentForm.content.trim()
                                }
                                onClick={() => createTextDocumentMutation.mutate(textDocumentForm)}
                                type="button"
                            >
                                {createTextDocumentMutation.isPending ? "Ingesting..." : "Create text document"}
                            </Button>
                        </ActionBar>
                    </Stack>
                </AdvancedSettings>

                <AdvancedSettings title="Upload a file">
                    <Stack gap="sm" className="pt-2">
                        <FormField
                            label="Upload description"
                            description="Optional context stored with the uploaded document."
                            value={uploadDescription}
                            onChange={(event) => setUploadDescription(event.currentTarget.value)}
                        />
                        <FileUploader
                            files={uploadFiles}
                            onFilesChange={setUploadFiles}
                            accept=".txt,.md,.json,.ndjson,text/plain,text/markdown,application/json"
                            disabled={uploadDocumentMutation.isPending}
                        />
                        <ActionBar align="start">
                            <Button
                                variant="default"
                                disabled={uploadDocumentMutation.isPending || !selectedFile}
                                onClick={handleUpload}
                                type="button"
                            >
                                {uploadDocumentMutation.isPending ? "Uploading..." : "Upload file"}
                            </Button>
                        </ActionBar>
                    </Stack>
                </AdvancedSettings>
            </Stack>
        </SectionCard>
    );
}
