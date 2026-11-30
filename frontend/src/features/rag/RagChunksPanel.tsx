import { PaginationControls } from "../../components/ui/pagination";
import { AdvancedSettings } from "../../components/ui/AdvancedSettings";
import { QueryBoundary } from "../../components/ui/QueryBoundary";
import { SectionCard } from "../../components/Section";
import { PAGE_SIZE } from "./useRagWorkspace";
import type { useRagWorkspace } from "./useRagWorkspace";

type Workspace = ReturnType<typeof useRagWorkspace>;
type Props = { workspace: Workspace };

function ChunkContent({ content }: { content: string }) {
    const long = content.length > 500;
    return (
        <>
            <p
                className={
                    long
                        ? "line-clamp-3 whitespace-pre-wrap break-words text-sm/5"
                        : "whitespace-pre-wrap break-words text-sm/5"
                }
            >
                {content}
            </p>
            {long && (
                <AdvancedSettings title="Full chunk text">
                    <p className="whitespace-pre-wrap break-words pt-2 text-sm/5">{content}</p>
                </AdvancedSettings>
            )}
        </>
    );
}

export function RagChunksPanel({ workspace }: Props) {
    return (
        <SectionCard title="Chunks" description="Browse indexed segments for this document.">
            <QueryBoundary
                isLoading={workspace.chunksQuery.isLoading}
                isError={workspace.chunksQuery.isError}
                error={workspace.chunksQuery.error}
                onRetry={() => void workspace.chunksQuery.refetch()}
            >
                {(workspace.chunksQuery.data?.items ?? []).length === 0 ? (
                    <p className="text-muted-foreground">No chunks yet — wait for indexing or re-index.</p>
                ) : (
                    <div className="flex flex-col gap-2">
                        {(workspace.chunksQuery.data?.items ?? []).map((chunk) => (
                            <div className="border-b border-border py-2 last:border-b-0" key={chunk.id}>
                                <span className="text-muted-foreground">
                                    #{chunk.chunk_index} · {chunk.token_count} tokens
                                </span>
                                <ChunkContent content={chunk.content} />
                            </div>
                        ))}
                    </div>
                )}
                <PaginationControls
                    count={workspace.chunksQuery.data?.total ?? 0}
                    page={Math.floor(workspace.chunkOffset / PAGE_SIZE)}
                    rowsPerPage={PAGE_SIZE}
                    onPageChange={(page) => workspace.setChunkOffset(page * PAGE_SIZE)}
                />
            </QueryBoundary>
        </SectionCard>
    );
}
