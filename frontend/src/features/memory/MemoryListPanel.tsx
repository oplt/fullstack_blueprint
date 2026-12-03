import { Brain } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/Feedback";
import { PaginationControls } from "@/components/ui/pagination";
import { QueryBoundary, QueryErrorAlert } from "@/components/ui/QueryBoundary";
import { SectionCard } from "@/components/Section";
import { Alert, AlertDescription } from "@/components/ui/alert";
import type { useMemoryWorkspace } from "./useMemoryWorkspace";
import { memoryReference } from "./api";

type Workspace = ReturnType<typeof useMemoryWorkspace>;
type Props = { workspace: Workspace };
type MemoryItem = Workspace["displayItems"][number];

function MemoryEmptyState({ isSearching }: { isSearching: boolean }) {
    return (
        <EmptyState
            icon={<Brain />}
            title={isSearching ? "No matching memories" : "No memories"}
            description={
                isSearching
                    ? "Try a broader query or remove a filter."
                    : "Adjust filters or run an agent that writes memory."
            }
        />
    );
}

function MemoryRow({ item, selected, onSelect }: { item: MemoryItem; selected: boolean; onSelect: () => void }) {
    return (
        <li>
            <Button
                type="button"
                variant={selected ? "secondary" : "ghost"}
                aria-pressed={selected}
                onClick={onSelect}
                className="h-auto w-full items-start justify-start whitespace-normal p-3 text-left"
            >
                <span className="flex min-w-0 flex-1 flex-col gap-1.5">
                    <span className="line-clamp-2 text-sm/5">
                        {item.content_available === false ? "Content unavailable" : item.content}
                    </span>
                    <span className="flex flex-wrap items-center gap-1.5">
                        <Badge variant="secondary">{item.metadata.memory_level}</Badge>
                        <Badge variant="outline">{item.status ?? "active"}</Badge>
                        <Badge variant="outline">{item.metadata.privacy}</Badge>
                        <Badge variant="outline">confidence {(item.metadata.confidence ?? 0).toFixed(2)}</Badge>
                        {item.ranking_score != null && (
                            <Badge variant="information">rank {item.ranking_score.toFixed(3)}</Badge>
                        )}
                        <span className="text-xs/4 text-muted-foreground">
                            {item.updated_at ? new Date(item.updated_at).toLocaleString() : "—"}
                        </span>
                    </span>
                </span>
            </Button>
        </li>
    );
}

function MemorySearchNotice({
    query,
    isSearching,
}: {
    query: Pick<Workspace["searchResultsQuery"], "data">;
    isSearching: boolean;
}) {
    if (!isSearching || query.data?.status !== "partial") return null;
    return (
        <Alert variant="warning">
            <AlertDescription>
                Some search channels are unavailable. These results may be incomplete. Try again.
            </AlertDescription>
        </Alert>
    );
}

export function MemoryListPanel({ workspace }: Props) {
    const {
        listQuery,
        searchResultsQuery,
        isSearching,
        displayItems,
        selectedId,
        setSelectedId,
        offset,
        pageSize,
        setOffset,
    } = workspace;
    const activeQuery = isSearching ? searchResultsQuery : listQuery;
    const { error, isError, isLoading } = activeQuery;
    const retry = () => void activeQuery.refetch();
    const count = isSearching ? displayItems.length : (listQuery.data?.total ?? 0);

    return (
        <SectionCard
            title={isSearching ? "Search results" : "Memory list"}
            description={
                isSearching
                    ? "Ranked matches for the current query and filters."
                    : "Select a memory to inspect it. Destructive actions require confirmation."
            }
        >
            <MemorySearchNotice query={searchResultsQuery} isSearching={isSearching} />
            {isError ? (
                <QueryErrorAlert
                    error={error}
                    fallback="Failed to load memories. Memory service may be disabled."
                    onRetry={retry}
                />
            ) : (
                <QueryBoundary isLoading={isLoading} isError={false}>
                    {displayItems.length === 0 ? (
                        <MemoryEmptyState isSearching={isSearching} />
                    ) : (
                        <ul className="flex max-h-[32rem] flex-col gap-1 overflow-y-auto pe-1">
                            {displayItems.map((item) => (
                                <MemoryRow
                                    key={item.id}
                                    item={item}
                                    selected={memoryReference(item) === selectedId}
                                    onSelect={() => setSelectedId(memoryReference(item))}
                                />
                            ))}
                        </ul>
                    )}
                    {!isSearching && (
                        <PaginationControls
                            count={count}
                            page={Math.floor(offset / pageSize)}
                            rowsPerPage={pageSize}
                            onPageChange={(page) => setOffset(page * pageSize)}
                        />
                    )}
                </QueryBoundary>
            )}
        </SectionCard>
    );
}
