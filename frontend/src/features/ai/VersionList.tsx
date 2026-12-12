import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { AdvancedSettings } from "../../components/ui/AdvancedSettings";
import { QueryErrorAlert } from "../../components/ui/QueryBoundary";
import { ActionBar } from "../../components/PageLayout";
import { PaginationControls } from "@/components/ui/pagination";
import type { AiStudioModel } from "./useAiStudioView";

export function VersionList({ model }: { model: AiStudioModel }) {
    const {
        selectedTemplateId,
        selectedTemplateVersions,
        versionsLoading,
        versionsIsError,
        versionsError,
        refetchVersions,
        activateVersionMutation,
        publishVersionMutation,
    } = model;

    return (
        <section className="flex min-w-0 flex-col gap-3 border-t border-border pt-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-base/6 font-semibold">Versions</h3>
                <Badge variant="secondary">{model.versionsPage?.total ?? selectedTemplateVersions.length}</Badge>
            </div>
            {versionsIsError && (
                <QueryErrorAlert
                    error={versionsError}
                    fallback="Failed to load prompt versions."
                    onRetry={() => void refetchVersions()}
                />
            )}
            {versionsLoading ? (
                <div className="flex flex-col gap-2">
                    {Array.from({ length: 2 }).map((_, index) => (
                        <Skeleton key={index} className="h-24 w-full" />
                    ))}
                </div>
            ) : selectedTemplateVersions.length > 0 ? (
                <div className="flex flex-col gap-2">
                    {selectedTemplateVersions.map((version) => (
                        <div
                            key={version.id}
                            className="flex min-w-0 flex-col gap-3 rounded-md border border-border p-3"
                        >
                            <div className="flex min-w-0 flex-wrap items-start justify-between gap-2">
                                <div className="min-w-0">
                                    <p className="text-sm/5 font-medium">v{version.version_number}</p>
                                    <p className="break-words text-sm text-muted-foreground">
                                        {version.provider_key}/{version.model_name}
                                    </p>
                                </div>
                                <div className="flex flex-row flex-wrap gap-2">
                                    {version.is_published && <Badge variant="success">published</Badge>}
                                    <Badge variant="outline">{version.rollout_percentage}% rollout</Badge>
                                </div>
                            </div>
                            <div className="min-w-0">
                                {version.user_prompt_template.length > 120 ? (
                                    <>
                                        <p className="line-clamp-2 break-words text-sm text-muted-foreground">
                                            {version.user_prompt_template}
                                        </p>
                                        <AdvancedSettings title="Full prompt template" className="mt-2">
                                            <p className="whitespace-pre-wrap break-words pt-2 text-sm/5">
                                                {version.user_prompt_template}
                                            </p>
                                        </AdvancedSettings>
                                    </>
                                ) : (
                                    <p className="whitespace-pre-wrap break-words text-sm text-muted-foreground">
                                        {version.user_prompt_template}
                                    </p>
                                )}
                            </div>
                            <ActionBar align="start">
                                <Button
                                    variant="outline"
                                    size="sm"
                                    onClick={() =>
                                        activateVersionMutation.mutate({
                                            templateId: selectedTemplateId,
                                            versionId: version.id,
                                        })
                                    }
                                    type="button"
                                >
                                    Set active
                                </Button>
                                <Button
                                    variant="outline"
                                    size="sm"
                                    onClick={() =>
                                        publishVersionMutation.mutate({
                                            templateId: selectedTemplateId,
                                            versionId: version.id,
                                            isPublished: !version.is_published,
                                        })
                                    }
                                    type="button"
                                >
                                    {version.is_published ? "Unpublish" : "Publish"}
                                </Button>
                            </ActionBar>
                        </div>
                    ))}
                </div>
            ) : (
                !versionsIsError && (
                    <p role="status" className="text-sm text-muted-foreground">
                        No versions yet. Create the first version for this template above.
                    </p>
                )
            )}
            {model.versionsPage && model.versionsPage.total > model.versionsPage.limit && (
                <PaginationControls
                    count={model.versionsPage.total}
                    page={model.versionPage}
                    rowsPerPage={model.versionsPage.limit}
                    onPageChange={model.setVersionPage}
                />
            )}
        </section>
    );
}
