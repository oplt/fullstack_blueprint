import { History } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { PaginationControls } from "@/components/ui/pagination";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { SectionCard } from "@/components/Section";
import type { useMemoryWorkspace } from "./useMemoryWorkspace";

type MemoryAuditPanelProps = {
    isOpen: boolean;
    onOpenChange: (open: boolean) => void;
    query: ReturnType<typeof useMemoryWorkspace>["auditQuery"];
    offset: number;
    pageSize: number;
    onPageChange: (page: number) => void;
};

export function MemoryAuditPanel({
    isOpen,
    onOpenChange,
    query,
    offset,
    pageSize,
    onPageChange,
}: MemoryAuditPanelProps) {
    return (
        <SectionCard
            title="Audit history"
            description="Remember and forget operations for your account."
            action={
                <Button variant="outline" size="sm" type="button" onClick={() => onOpenChange(!isOpen)}>
                    <History />
                    {isOpen ? "Hide" : "Show"}
                </Button>
            }
        >
            {!isOpen ? (
                <p className="text-sm text-muted-foreground">Audit history is hidden.</p>
            ) : (
                <QueryBoundary
                    isLoading={query.isLoading}
                    isError={query.isError}
                    error={query.error}
                    onRetry={() => void query.refetch()}
                >
                    {(query.data?.items ?? []).length === 0 ? (
                        <p className="text-sm text-muted-foreground">No audit entries yet.</p>
                    ) : (
                        <ul className="flex max-h-80 flex-col gap-2 overflow-y-auto pe-1">
                            {(query.data?.items ?? []).map((log) => (
                                <li key={log.id} className="flex flex-col gap-1 rounded-md border border-border p-2">
                                    <div className="flex flex-wrap items-center gap-2">
                                        <Badge variant={log.operation === "forget" ? "destructive" : "secondary"}>
                                            {log.operation}
                                        </Badge>
                                        {log.memory_level && <Badge variant="outline">{log.memory_level}</Badge>}
                                        <span className="text-xs/4 text-muted-foreground">
                                            {new Date(log.created_at).toLocaleString()}
                                        </span>
                                    </div>
                                    <p className="text-xs/4 text-muted-foreground break-words">
                                        Agent {log.agent_id ?? "—"}
                                        {log.source_ref ? ` · ${log.source_ref}` : ""}
                                    </p>
                                </li>
                            ))}
                        </ul>
                    )}
                    <PaginationControls
                        count={query.data?.total ?? 0}
                        page={Math.floor(offset / pageSize)}
                        rowsPerPage={pageSize}
                        onPageChange={onPageChange}
                    />
                </QueryBoundary>
            )}
        </SectionCard>
    );
}
