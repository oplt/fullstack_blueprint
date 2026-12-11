import { CircleCheck, Database, FileText, Sparkles } from "lucide-react";
import { useCapabilityAvailability } from "../capabilities/hooks";
import { useTabQueryParam } from "../../app/searchParams";
import { PageHeader, PageShell, PageTabs, TabsPanel } from "../../components/PageLayout";
import { QueryErrorAlert } from "../../components/ui/QueryBoundary";
import { MetricGrid, StatCard, StatCardSkeletonGrid } from "../../components/Metrics";
import { ResponsiveCardGrid } from "../../components/Section";
import { Skeleton } from "../../components/ui/skeleton";
import { PromptLibraryPanel } from "./PromptLibraryPanel";
import { RetrievalDocumentsPanel } from "./RetrievalDocumentsPanel";
import { ReviewsEvaluationsPanel } from "./ReviewsEvaluationsPanel";
import { RunPlaygroundPanel } from "./RunPlaygroundPanel";
import { VersionBuilderPanel } from "./VersionBuilderPanel";
import { useAiStudioView } from "./useAiStudioView";

type AiStudioModel = ReturnType<typeof useAiStudioView>;
type AiStudioTab = "prompts" | "documents" | "versions" | "run" | "evaluations";

const PANEL_TABS: ReadonlyArray<{ value: AiStudioTab; label: string }> = [
    { value: "prompts", label: "Prompts" },
    { value: "documents", label: "Documents" },
    { value: "versions", label: "Versions" },
    { value: "run", label: "Run" },
    { value: "evaluations", label: "Evaluations" },
];
const BASE_TAB_VALUES = ["prompts", "versions", "run", "evaluations"] as const;
const ALL_TAB_VALUES = ["prompts", "documents", "versions", "run", "evaluations"] as const;

function tabValuesFor(ragEnabled: boolean): readonly AiStudioTab[] {
    return ragEnabled ? ALL_TAB_VALUES : BASE_TAB_VALUES;
}

function visiblePanelTabs(ragEnabled: boolean) {
    return ragEnabled ? PANEL_TABS : PANEL_TABS.filter((item) => item.value !== "documents");
}

function AiStudioMetrics({ model, ragEnabled }: { model: AiStudioModel; ragEnabled: boolean }) {
    return (
        <MetricGrid columns={4} className="@min-[960px]/page-content:grid-cols-4">
            <StatCard
                dense
                label="Prompt templates"
                value={model.promptTemplates.length}
                description="Reusable prompts with version history"
                icon={<Sparkles />}
            />
            {ragEnabled && (
                <StatCard
                    dense
                    label="Documents"
                    value={model.documents.length}
                    description="Indexed retrieval sources"
                    icon={<FileText />}
                    color="secondary"
                />
            )}
            <StatCard
                dense
                label="Pending reviews"
                value={model.reviews.filter((item) => item.status === "pending").length}
                description="Runs waiting for human review"
                icon={<CircleCheck />}
                color="warning"
            />
            <StatCard
                dense
                label="Datasets"
                value={model.datasets.length}
                description="Saved evaluation datasets"
                icon={<Database />}
                color="success"
            />
        </MetricGrid>
    );
}

function AiStudioWorkspace({ model, ragEnabled }: { model: AiStudioModel; ragEnabled: boolean }) {
    const [tab, setTab] = useTabQueryParam<AiStudioTab>(tabValuesFor(ragEnabled), "prompts");
    return (
        <PageShell width="wide">
            <PageHeader title="AI Studio" description="Build prompts, run evaluations, and review AI-assisted work." />
            <AiStudioMetrics model={model} ragEnabled={ragEnabled} />
            <PageTabs
                value={tab}
                onChange={setTab}
                tabs={[...visiblePanelTabs(ragEnabled)]}
                ariaLabel="AI Studio panels"
                className="mb-0"
            >
                <TabsPanel value="prompts" keepMounted>
                    <PromptLibraryPanel m={model} />
                </TabsPanel>
                {ragEnabled && (
                    <TabsPanel value="documents" keepMounted>
                        <RetrievalDocumentsPanel m={model} />
                    </TabsPanel>
                )}
                <TabsPanel value="versions" keepMounted>
                    <VersionBuilderPanel m={model} />
                </TabsPanel>
                <TabsPanel value="run" keepMounted>
                    <RunPlaygroundPanel m={model} />
                </TabsPanel>
                <TabsPanel value="evaluations" keepMounted>
                    <ReviewsEvaluationsPanel m={model} />
                </TabsPanel>
            </PageTabs>
        </PageShell>
    );
}

export default function AiStudioPage() {
    const m = useAiStudioView();
    const { data: availability } = useCapabilityAvailability();
    const ragEnabled = availability?.available_features.includes("rag") ?? false;

    if (m.isLoading)
        return (
            <PageShell width="wide">
                <StatCardSkeletonGrid />
                <ResponsiveCardGrid columns={2}>
                    <Skeleton className="h-72 w-full rounded-lg" />
                    <Skeleton className="h-72 w-full rounded-lg" />
                    <Skeleton className="h-72 w-full rounded-lg" />
                    <Skeleton className="h-72 w-full rounded-lg" />
                </ResponsiveCardGrid>
            </PageShell>
        );
    if (m.isError || !m.overview)
        return (
            <PageShell width="wide">
                <QueryErrorAlert
                    error={m.error ?? new Error("Failed to load AI studio overview.")}
                    fallback="Failed to load AI studio overview."
                    onRetry={() => void m.refetch()}
                />
            </PageShell>
        );

    return <AiStudioWorkspace model={m} ragEnabled={ragEnabled} />;
}
