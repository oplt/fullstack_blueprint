import { Trash2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { SectionCard } from "@/components/Section";
import {
    extractMemoryRelations,
    type MemoryAuditLog,
    type MemoryItem,
    type MemoryVersion,
} from "@/features/memory/api";
import { MemoryProvenance } from "./MemoryProvenance";

type MemoryDetailProps = {
    item: MemoryItem | null;
    isLoading: boolean;
    isError: boolean;
    error: unknown;
    onRetry: () => void;
    onForget: () => void;
    onSelectMemory?: (memoryId: string) => void;
    history: MemoryAuditLog[];
    isHistoryLoading: boolean;
    isHistoryError: boolean;
    versions: MemoryVersion[];
    isVersionsLoading: boolean;
    isVersionsError: boolean;
};

function DetailRow({ label, children }: { label: string; children: React.ReactNode }) {
    return (
        <div className="grid grid-cols-[8rem_minmax(0,1fr)] gap-2 text-sm/5">
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="min-w-0 break-words">{children}</dd>
        </div>
    );
}

function MemoryHistory({
    history,
    isLoading,
    isError,
}: {
    history: MemoryAuditLog[];
    isLoading: boolean;
    isError: boolean;
}) {
    if (isLoading) {
        return <p className="text-sm text-muted-foreground">Loading history…</p>;
    }
    if (isError) {
        return <p className="text-sm text-muted-foreground">History could not be loaded.</p>;
    }
    if (history.length === 0) {
        return <p className="text-sm text-muted-foreground">No recorded history yet.</p>;
    }
    return (
        <ul className="flex flex-col gap-1 text-sm/5">
            {history.map((entry) => (
                <li key={entry.id} className="flex flex-wrap items-center gap-2">
                    <Badge variant="outline">{entry.operation}</Badge>
                    <span className="text-muted-foreground">{new Date(entry.created_at).toLocaleString()}</span>
                    {entry.source_ref ? (
                        <span className="min-w-0 break-words text-muted-foreground">· {entry.source_ref}</span>
                    ) : null}
                </li>
            ))}
        </ul>
    );
}

function MemoryVersions({
    versions,
    isLoading,
    isError,
}: {
    versions: MemoryVersion[];
    isLoading: boolean;
    isError: boolean;
}) {
    if (isLoading) return <p className="text-sm text-muted-foreground">Loading versions…</p>;
    if (isError) return <p className="text-sm text-muted-foreground">Versions could not be loaded.</p>;
    if (!versions.length) return <p className="text-sm text-muted-foreground">No versions available.</p>;
    return (
        <ol className="flex flex-col gap-2 text-sm/5">
            {versions.map((version) => (
                <li key={version.memory.registry_id ?? version.memory.id} className="min-w-0 rounded-md border p-2">
                    <div className="flex flex-wrap items-center gap-2">
                        <Badge variant="outline">Version {version.memory.metadata.version ?? 1}</Badge>
                        <Badge variant="secondary">{version.memory.status}</Badge>
                        {version.changed_at ? (
                            <span className="text-muted-foreground">
                                {new Date(version.changed_at).toLocaleString()}
                            </span>
                        ) : null}
                    </div>
                    <p className="mt-1 whitespace-pre-wrap break-words">
                        {version.memory.content_available ? version.memory.content : "Content unavailable or purged."}
                    </p>
                    {version.reason ? <p className="text-muted-foreground">Reason: {version.reason}</p> : null}
                </li>
            ))}
        </ol>
    );
}

function MemoryTags({ item }: { item: MemoryItem }) {
    return (
        <div className="flex flex-wrap gap-1.5">
            <Badge variant="secondary">{item.metadata.memory_level}</Badge>
            <Badge variant="outline">{item.status ?? "active"}</Badge>
            <Badge variant="outline">{item.metadata.memory_type}</Badge>
            <Badge variant="outline">{item.metadata.privacy}</Badge>
            <Badge variant="outline">confidence {(item.metadata.confidence ?? 0).toFixed(2)}</Badge>
            <Badge variant="outline">importance {(item.metadata.importance ?? 0.5).toFixed(2)}</Badge>
            {item.score != null && <Badge variant="information">provider score {item.score.toFixed(3)}</Badge>}
        </div>
    );
}

function MemoryEntities({ entities }: { entities?: string[] }) {
    if (!entities?.length) return null;
    return <DetailRow label="Entities">{entities.join(", ")}</DetailRow>;
}

function MemoryRevision({ item }: { item: MemoryItem }) {
    return (
        <>
            <DetailRow label="Version">{item.metadata.version ?? 1}</DetailRow>
            <DetailRow label="Consent">{item.metadata.consent_status ?? "unknown"}</DetailRow>
            <DetailRow label="Valid from">{item.metadata.valid_from ?? "unspecified"}</DetailRow>
            <DetailRow label="Expires">{item.metadata.expires_at ?? "unspecified"}</DetailRow>
            <DetailRow label="Review expires">{item.review_expires_at ?? "not pending"}</DetailRow>
            <DetailRow label="Superseded by">{item.superseded_by ?? "none"}</DetailRow>
        </>
    );
}

function MemoryOrigin({ item }: { item: MemoryItem }) {
    return (
        <>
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
                {item.metadata.last_seen_at ? new Date(item.metadata.last_seen_at).toLocaleString() : "—"}
            </DetailRow>
            <DetailRow label="Last confirmed">
                {item.metadata.last_confirmed_at ? new Date(item.metadata.last_confirmed_at).toLocaleString() : "—"}
            </DetailRow>
        </>
    );
}

function MemoryRelations({ item, onSelectMemory }: { item: MemoryItem; onSelectMemory?: (memoryId: string) => void }) {
    const { targets, status } = extractMemoryRelations(item);
    if (targets.length === 0 && status !== "unknown") return null;
    return (
        <div className="flex flex-col gap-1.5 text-sm/5">
            <h3 className="font-medium">Relations & conflicts</h3>
            {status === "unknown" && (
                <p className="text-muted-foreground">Relation check was unavailable; confirm or correct manually.</p>
            )}
            {targets.length > 0 && (
                <ul className="flex flex-col gap-1.5">
                    {targets.map((target) => (
                        <li
                            key={`${target.relation}:${target.id}`}
                            className="flex flex-wrap items-center justify-between gap-2 rounded-md border p-2"
                        >
                            <div className="flex min-w-0 items-center gap-2">
                                <Badge variant={target.relation === "contradicts" ? "destructive" : "outline"}>
                                    {target.relation}
                                </Badge>
                                <span className="min-w-0 break-all text-muted-foreground">{target.id}</span>
                            </div>
                            {onSelectMemory ? (
                                <Button
                                    type="button"
                                    variant="outline"
                                    size="sm"
                                    onClick={() => onSelectMemory(target.id)}
                                >
                                    Inspect target
                                </Button>
                            ) : null}
                        </li>
                    ))}
                </ul>
            )}
        </div>
    );
}

export function MemoryDetail({
    item,
    isLoading,
    isError,
    error,
    onRetry,
    onForget,
    onSelectMemory,
    history,
    isHistoryLoading,
    isHistoryError,
    versions,
    isVersionsLoading,
    isVersionsError,
}: MemoryDetailProps) {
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
                        <p className="whitespace-pre-wrap break-words text-sm/5">
                            {item.content_available === false
                                ? "Content unavailable. The registry metadata remains available."
                                : item.content}
                        </p>
                        <MemoryTags item={item} />
                        <dl className="flex flex-col gap-1.5">
                            <MemoryRevision item={item} />
                            <MemoryOrigin item={item} />
                            <MemoryEntities entities={item.metadata.entities} />
                        </dl>
                        <MemoryProvenance item={item} />
                        <MemoryRelations item={item} onSelectMemory={onSelectMemory} />
                        <div className="flex flex-col gap-1.5">
                            <h3 className="text-sm font-medium">Versions</h3>
                            <MemoryVersions
                                versions={versions}
                                isLoading={isVersionsLoading}
                                isError={isVersionsError}
                            />
                        </div>
                        <div className="flex flex-col gap-1.5">
                            <h3 className="text-sm font-medium">Audit events</h3>
                            <MemoryHistory history={history} isLoading={isHistoryLoading} isError={isHistoryError} />
                        </div>
                    </div>
                )}
            </QueryBoundary>
        </SectionCard>
    );
}
