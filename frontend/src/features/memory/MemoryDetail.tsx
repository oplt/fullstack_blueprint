import { Trash2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { SectionCard } from "@/components/Section";
import type { MemoryItem } from "@/features/memory/api";

type MemoryDetailProps = {
    item: MemoryItem | null;
    isLoading: boolean;
    isError: boolean;
    error: unknown;
    onRetry: () => void;
    onForget: () => void;
};

function DetailRow({ label, children }: { label: string; children: React.ReactNode }) {
    return (
        <div className="grid grid-cols-[8rem_minmax(0,1fr)] gap-2 text-sm/5">
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="min-w-0 break-words">{children}</dd>
        </div>
    );
}

export function MemoryDetail({ item, isLoading, isError, error, onRetry, onForget }: MemoryDetailProps) {
    return (
        <SectionCard
            title="Memory detail"
            description="Source, confidence, privacy and timestamps."
            action={
                <Button variant="destructive" size="sm" disabled={!item} onClick={onForget} type="button">
                    <Trash2 />
                    Forget
                </Button>
            }
        >
            <QueryBoundary isLoading={isLoading} isError={isError} error={error} onRetry={onRetry}>
                {!item ? (
                    <p className="text-sm text-muted-foreground">Select a memory to inspect it.</p>
                ) : (
                    <div className="flex min-w-0 flex-col gap-3">
                        <p className="whitespace-pre-wrap break-words text-sm/5">{item.content}</p>
                        <div className="flex flex-wrap gap-1.5">
                            <Badge variant="secondary">{item.metadata.memory_level}</Badge>
                            <Badge variant="outline">{item.metadata.memory_type}</Badge>
                            <Badge variant="outline">{item.metadata.privacy}</Badge>
                            <Badge variant="outline">confidence {item.metadata.confidence.toFixed(2)}</Badge>
                            {item.score != null && <Badge variant="information">score {item.score.toFixed(3)}</Badge>}
                        </div>
                        <dl className="flex flex-col gap-1.5">
                            <DetailRow label="Source">
                                {item.metadata.source}
                                {item.metadata.source_ref ? ` · ${item.metadata.source_ref}` : ""}
                            </DetailRow>
                            <DetailRow label="Agent">
                                {item.metadata.agent_id}
                                {item.metadata.project_id ? ` · project ${item.metadata.project_id}` : ""}
                                {item.metadata.run_id ? ` · run ${item.metadata.run_id}` : ""}
                            </DetailRow>
                            <DetailRow label="Created">
                                {item.metadata.created_at ? new Date(item.metadata.created_at).toLocaleString() : "—"}
                            </DetailRow>
                            <DetailRow label="Last seen">
                                {item.metadata.last_seen_at
                                    ? new Date(item.metadata.last_seen_at).toLocaleString()
                                    : "—"}
                            </DetailRow>
                            <DetailRow label="Last confirmed">
                                {item.metadata.last_confirmed_at
                                    ? new Date(item.metadata.last_confirmed_at).toLocaleString()
                                    : "—"}
                            </DetailRow>
                        </dl>
                    </div>
                )}
            </QueryBoundary>
        </SectionCard>
    );
}
