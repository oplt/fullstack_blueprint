import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { MessageCircleQuestion } from "lucide-react";
import { SectionCard } from "../../components/Section";
import { Stack } from "../../components/PageLayout";
import type { useRagWorkspace } from "./useRagWorkspace";
import { RagEvaluationAnswer } from "./RagEvaluationAnswer";

type RagWorkspace = ReturnType<typeof useRagWorkspace>;
type Props = { workspace: RagWorkspace };

export function RagEvaluationPanel({ workspace }: Props) {
    return (
        <SectionCard
            title="Evaluation"
            description="Grounded ask with citation coverage and retrieval-relevance signals for this response."
        >
            <Stack gap="md">
                <FormField
                    label="Question"
                    value={workspace.askQuery}
                    onChange={(e: any) => workspace.setAskQuery(e.target.value)}
                    as="textarea"
                    rows={2}
                />
                <div className="flex justify-end">
                    <Button
                        variant="default"
                        disabled={!workspace.askQuery.trim() || workspace.askMutation.isPending}
                        onClick={() =>
                            workspace.askMutation.mutate({
                                query: workspace.askQuery.trim(),
                                projectId: workspace.projectId || undefined,
                                documentId: workspace.selectedDocumentId ?? undefined,
                            })
                        }
                        type="button"
                    >
                        <MessageCircleQuestion />
                        Ask (grounded)
                    </Button>
                </div>
                <RagEvaluationAnswer workspace={workspace} />
            </Stack>
        </SectionCard>
    );
}
