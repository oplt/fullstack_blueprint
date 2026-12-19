import { Search, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { SectionCard } from "@/components/Section";
import { MEMORY_LEVELS, useMemoryWorkspace } from "./useMemoryWorkspace";

type Workspace = ReturnType<typeof useMemoryWorkspace>;
type Props = { workspace: Workspace };

export function MemoryFiltersPanel({ workspace }: Props) {
    const {
        memoryLevel,
        setMemoryLevel,
        setOffset,
        clearSearch,
        projectId,
        setProjectId,
        projects,
        projectsEnabled,
        agentId,
        setAgentId,
        searchQuery,
        setSearchQuery,
        searchResultsQuery,
        submitSearch,
        isSearching,
        runId,
        setRunId,
        status,
        setStatus,
        setSelectedId,
    } = workspace;
    const resetScope = () => {
        setOffset(0);
        clearSearch();
        setSelectedId(null);
    };
    const missingScope = (memoryLevel === "session" && !runId.trim()) || (memoryLevel === "project" && !projectId);

    return (
        <SectionCard
            title="Filters & search"
            description="Lists cover all accessible owned scopes. Search uses active memories and defaults to agent default when blank."
            action={
                isSearching ? (
                    <Button variant="outline" size="sm" onClick={clearSearch} type="button">
                        <X />
                        Clear search
                    </Button>
                ) : null
            }
        >
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                <FormField
                    as="select"
                    label="Memory level"
                    value={memoryLevel}
                    onChange={(event) => {
                        setMemoryLevel(event.target.value);
                        resetScope();
                    }}
                >
                    <option value="">All levels</option>
                    {MEMORY_LEVELS.map((level) => (
                        <option key={level} value={level}>
                            {level}
                        </option>
                    ))}
                </FormField>
                {projectsEnabled && (
                    <FormField
                        as="select"
                        label="Project"
                        value={projectId}
                        onChange={(event) => {
                            setProjectId(event.target.value);
                            resetScope();
                        }}
                    >
                        <option value="">All projects</option>
                        {projects.map((project) => (
                            <option key={project.id} value={project.id}>
                                {project.name}
                            </option>
                        ))}
                    </FormField>
                )}
                <FormField
                    label="Agent ID"
                    maxLength={128}
                    value={agentId}
                    onChange={(event) => {
                        setAgentId(event.target.value);
                        resetScope();
                    }}
                    placeholder="All agents"
                />
                <FormField
                    as="select"
                    label="Memory status"
                    value={status}
                    onChange={(event) => {
                        setStatus(event.target.value);
                        resetScope();
                    }}
                >
                    <option value="active">Active</option>
                    <option value="pending_confirmation">Pending review</option>
                    <option value="all">All states</option>
                    <option value="superseded">Superseded</option>
                    <option value="corrected">Corrected</option>
                    <option value="expired">Expired</option>
                    <option value="delete_pending">Deletion pending</option>
                    <option value="rejected">Rejected</option>
                    <option value="quarantined">Quarantined</option>
                    <option value="confirming">Confirmation in progress</option>
                    <option value="approval_uncertain">Approval uncertain</option>
                    <option value="deleted">Deleted</option>
                </FormField>
                <FormField
                    label="Run ID"
                    value={runId}
                    placeholder="Required for session search"
                    onChange={(event) => {
                        setRunId(event.target.value);
                        resetScope();
                    }}
                />
                <div className="flex min-w-0 items-end gap-2">
                    <div className="min-w-0 flex-1">
                        <FormField
                            label="Search query"
                            maxLength={2000}
                            value={searchQuery}
                            onChange={(event) => setSearchQuery(event.target.value)}
                            onKeyDown={(event) => {
                                if (event.key === "Enter") {
                                    event.preventDefault();
                                    submitSearch();
                                }
                            }}
                        />
                    </div>
                    <Button
                        variant="default"
                        size="icon"
                        aria-label="Search memories"
                        disabled={
                            !searchQuery.trim() || searchResultsQuery.isLoading || missingScope || status !== "active"
                        }
                        onClick={submitSearch}
                        type="button"
                    >
                        <Search />
                    </Button>
                </div>
            </div>
            {missingScope && (
                <p role="status" className="text-sm text-muted-foreground">
                    Choose a project or enter a run ID for scoped search.
                </p>
            )}
        </SectionCard>
    );
}
