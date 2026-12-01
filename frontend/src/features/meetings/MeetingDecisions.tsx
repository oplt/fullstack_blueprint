import { useState } from "react";
import { FileText } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

import { MeetingEvidenceDialog } from "./MeetingEvidenceDialog";
import type { MeetingDecision, MeetingEvidence } from "./types";

export function MeetingDecisions({ decisions, meetingId }: { decisions: MeetingDecision[]; meetingId?: string }) {
    const [evidence, setEvidence] = useState<{ title: string; items: MeetingEvidence[] } | null>(null);
    if (!decisions.length) {
        return <p className="text-sm/5 text-muted-foreground">No evidence-backed decisions were extracted.</p>;
    }
    return (
        <div className="flex flex-col gap-2">
            <ul className="flex flex-col gap-2" aria-label="Meeting decisions">
                {decisions.map((decision) => {
                    const items = (decision.evidence_json ?? []).filter(
                        (item): item is MeetingEvidence => Boolean(item) && typeof item === "object",
                    );
                    return (
                        <li key={decision.id} className="rounded-lg border border-border p-3">
                            <div className="flex min-w-0 flex-wrap items-start justify-between gap-2">
                                <div className="min-w-0 flex-1">
                                    <div className="flex flex-wrap items-center gap-2">
                                        <Badge
                                            variant={
                                                decision.status === "confirmed"
                                                    ? "success"
                                                    : decision.status === "rejected" || decision.status === "superseded"
                                                      ? "warning"
                                                      : "outline"
                                            }
                                        >
                                            {decision.status}
                                        </Badge>
                                        <h3 className="min-w-0 truncate text-sm/5 font-semibold">{decision.title}</h3>
                                    </div>
                                    {decision.rationale ? (
                                        <p className="mt-1 whitespace-pre-wrap text-sm/5 text-muted-foreground">
                                            {decision.rationale}
                                        </p>
                                    ) : null}
                                </div>
                                {items.length ? (
                                    <Button
                                        type="button"
                                        size="sm"
                                        variant="ghost"
                                        onClick={() => setEvidence({ title: decision.title, items })}
                                    >
                                        <FileText className="size-3.5" /> Evidence
                                    </Button>
                                ) : null}
                            </div>
                        </li>
                    );
                })}
            </ul>
            <MeetingEvidenceDialog
                meetingId={meetingId}
                open={evidence !== null}
                onOpenChange={(open) => !open && setEvidence(null)}
                title={evidence?.title ?? ""}
                evidence={evidence?.items ?? []}
            />
        </div>
    );
}
