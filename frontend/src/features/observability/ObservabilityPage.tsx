import { Button } from "@/components/ui/button";
import { ExternalLink } from "lucide-react";
import { AdministrationTabs } from "../../app/AdministrationTabs";
import { useTabQueryParam } from "../../app/searchParams";
import { PageHeader, PageShell, PageTabs, PageToolbar, TabsPanel } from "../../components/PageLayout";
import { InvestigationContextFields } from "./InvestigationContextFields";
import { ObservabilityHealthGrid } from "./ObservabilityHealthGrid";
import { ObservabilityShortcuts } from "./ObservabilityShortcuts";
import { useObservabilityView } from "./useObservabilityView";
import { buildGrafanaUrl, openExternalUrl } from "./urlBuilders";

const OBSERVABILITY_TABS = ["context", "health", "shortcuts"] as const;

export default function ObservabilityPage() {
    const model = useObservabilityView();
    const links = model.linksQuery.data;
    const [tab, setTab] = useTabQueryParam(OBSERVABILITY_TABS, "context");

    return (
        <PageShell width="wide">
            <AdministrationTabs />
            <PageHeader
                title="Observability"
                description="Inspect service health, diagnostics, and operational shortcuts."
            />
            <PageToolbar>
                <Button
                    variant="default"
                    disabled={!model.technicalAccess || !links?.dashboards.application_overview.url}
                    onClick={() => {
                        const url = buildGrafanaUrl(links?.dashboards.application_overview.url, model.context);
                        if (url) openExternalUrl(url);
                    }}
                    type="button"
                >
                    <ExternalLink />
                    Open Grafana
                </Button>
            </PageToolbar>
            {model.linksQuery.isError && (
                <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                    Observability links are unavailable. Health checks can still render when the status endpoint
                    responds.
                </div>
            )}
            <PageTabs
                value={tab}
                onChange={setTab}
                tabs={[
                    { value: "context", label: "Investigation context" },
                    { value: "health", label: "System health" },
                    { value: "shortcuts", label: "Shortcuts" },
                ]}
                ariaLabel="Observability panels"
                className="mb-0"
            >
                <TabsPanel value="context">
                    <InvestigationContextFields filters={model.filters} setters={model.setters} />
                </TabsPanel>
                <TabsPanel value="health">
                    <ObservabilityHealthGrid healthItems={model.healthItems} statusQuery={model.statusQuery} />
                </TabsPanel>
                <TabsPanel value="shortcuts">
                    <ObservabilityShortcuts
                        context={model.context}
                        isAdmin={model.isAdmin}
                        linksQuery={model.linksQuery}
                    />
                </TabsPanel>
            </PageTabs>
        </PageShell>
    );
}
