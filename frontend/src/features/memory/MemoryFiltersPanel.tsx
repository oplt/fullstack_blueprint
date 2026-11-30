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
    } = workspace;

    return (
        <SectionCard
            title="Filters & search"
            description="Scope by level, project and agent, then search retained memories."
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
                        setOffset(0);
                        clearSearch();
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
                            setOffset(0);
                            clearSearch();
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
                    value={agentId}
                    onChange={(event) => {
                        setAgentId(event.target.value);
                        setOffset(0);
                        clearSearch();
                    }}
                />
                <div className="flex min-w-0 items-end gap-2">
                    <div className="min-w-0 flex-1">
                        <FormField
                            label="Search query"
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
                        disabled={!searchQuery.trim() || searchResultsQuery.isLoading}
                        onClick={submitSearch}
                        type="button"
                    >
                        <Search />
                    </Button>
                </div>
            </div>
        </SectionCard>
    );
}
