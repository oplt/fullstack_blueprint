import { ShieldAlert } from "lucide-react";

import { Button } from "@/components/ui/button";

export type AssistantActionProposal = {
    approvalId: string;
    runId: string;
    toolIdentifier?: string;
    reason?: string;
    parameters?: Record<string, unknown>;
    expiresAt?: string;
};

function parameterValue(value: unknown): string {
    if (value == null) return "—";
    if (typeof value === "string") return value;
    if (typeof value === "number" || typeof value === "boolean") return String(value);
    return JSON.stringify(value);
}

export function AssistantActionCard({
    proposal,
    busy,
    error,
    onResolve,
}: {
    proposal: AssistantActionProposal;
    busy?: boolean;
    error?: string;
    onResolve: (approved: boolean) => void;
}) {
    return (
        <section
            aria-label="Assistant action approval"
            className="flex flex-col gap-2 rounded-lg border border-warning/40 bg-warning-soft p-3"
        >
            <div className="flex gap-2">
                <ShieldAlert className="mt-0.5 size-4 text-warning-foreground" aria-hidden="true" />
                <div className="min-w-0 flex-1">
                    <h3 className="font-semibold">Approve this action?</h3>
                    <p className="mt-1 text-sm/5 text-muted-foreground">
                        {proposal.reason ?? "The assistant proposed an application operation."}
                    </p>
                    {proposal.toolIdentifier ? (
                        <p className="mt-1 text-xs/4 text-muted-foreground">
                            Operation: <span className="font-medium">{proposal.toolIdentifier}</span>
                        </p>
                    ) : null}
                    {proposal.parameters && Object.keys(proposal.parameters).length ? (
                        <dl className="mt-2 grid grid-cols-[minmax(6rem,auto)_1fr] gap-x-2 gap-y-1 text-xs/4">
                            {Object.entries(proposal.parameters).map(([key, value]) => (
                                <div key={key} className="contents">
                                    <dt className="truncate font-medium">{key}</dt>
                                    <dd className="min-w-0 overflow-wrap-anywhere text-muted-foreground">
                                        {parameterValue(value)}
                                    </dd>
                                </div>
                            ))}
                        </dl>
                    ) : null}
                    {error ? (
                        <p role="alert" className="mt-1 text-xs/4 text-destructive-deep">
                            {error}
                        </p>
                    ) : null}
                </div>
            </div>
            <div className="flex flex-wrap gap-2">
                <Button
                    type="button"
                    disabled={busy || !proposal.toolIdentifier || !proposal.parameters}
                    onClick={() => onResolve(true)}
                >
                    {busy ? "Processing…" : "Approve action"}
                </Button>
                <Button type="button" variant="outline" disabled={busy} onClick={() => onResolve(false)}>
                    Decline
                </Button>
            </div>
        </section>
    );
}
