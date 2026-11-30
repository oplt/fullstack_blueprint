import { useInfiniteQuery } from "@tanstack/react-query";
import { History } from "lucide-react";
import { useState } from "react";

import { messagingApi, type JobStatus, type Message, type Provider } from "@/api/messaging";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { SectionCard } from "@/components/Section";
import { queryKeys } from "@/lib/queryKeys";
import { EmptyState } from "@/components/Feedback";

import { errorText, isPending, safeCode, STATUS_LABELS, PROVIDER_LABELS } from "./messagingModel";

const STATUSES: JobStatus[] = [
    "pending",
    "generating",
    "ready_to_send",
    "sending",
    "accepted",
    "failed",
    "uncertain",
    "cancelled",
];

function statusVariant(status: JobStatus) {
    if (status === "accepted") return "success" as const;
    if (status === "failed") return "destructive" as const;
    if (status === "uncertain") return "warning" as const;
    if (status === "cancelled") return "outline" as const;
    return "secondary" as const;
}

function MessageRow({ message }: { message: Message }) {
    return (
        <article className="grid gap-ui-xxs border-b border-border pb-ui-sm">
            <div className="flex flex-wrap items-center gap-ui-xs">
                <Badge variant="outline">{PROVIDER_LABELS[message.provider]}</Badge>
                <Badge variant={statusVariant(message.status)}>{STATUS_LABELS[message.status]}</Badge>
                <span className="ds-muted-caption">
                    {message.direction} · {new Date(message.created_at).toLocaleString()}
                </span>
            </div>
            <p className="whitespace-pre-wrap break-words text-body-md">{message.text}</p>
            {message.reply && (
                <p className="whitespace-pre-wrap break-words ds-muted-copy">AI: {message.reply}</p>
            )}
            {message.error && <p className="ds-muted-caption">Error: {safeCode(message.error)}</p>}
        </article>
    );
}

// eslint-disable-next-line complexity
export function MessagingHistory({ userId }: { userId: string }) {
    const [provider, setProvider] = useState<Provider | "">("");
    const [status, setStatus] = useState<JobStatus | "">("");
    const filters = { provider: provider || undefined, status: status || undefined, limit: 20 };
    const query = useInfiniteQuery({
        queryKey: queryKeys.messaging.messages(userId, filters),
        queryFn: ({ pageParam, signal }) =>
            messagingApi.messages({ ...filters, cursor: pageParam as string | null }, signal),
        initialPageParam: null as string | null,
        getNextPageParam: (page) => page.next_cursor,
        refetchInterval: (queryState) => {
            const items = queryState.state.data?.pages.flatMap((page) => page.items) ?? [];
            return items.some((item) => isPending(item.status)) ? 5000 : false;
        },
    });
    const items = query.data?.pages.flatMap((page) => page.items) ?? [];
    return (
        <SectionCard
            title="Recent activity"
            description="Accepted means the provider accepted the message; it does not guarantee device delivery or read receipts."
        >
            <div className="mb-ui-sm flex flex-wrap items-end gap-ui-sm">
                <FormField as="select" label="Provider" value={provider} onChange={(event) => setProvider(event.target.value as Provider | "")}>
                    <option value="">All providers</option>
                    <option value="telegram">Telegram</option>
                    <option value="whatsapp">WhatsApp</option>
                </FormField>
                <FormField as="select" label="Status" value={status} onChange={(event) => setStatus(event.target.value as JobStatus | "")}>
                    <option value="">All statuses</option>
                    {STATUSES.map((value) => (
                        <option key={value} value={value}>
                            {STATUS_LABELS[value]}
                        </option>
                    ))}
                </FormField>
            </div>
            {query.isPending && <p role="status">Loading activity…</p>}
            {query.isError && (
                <div role="alert" className="grid gap-ui-sm">
                    <p>{errorText(query.error)}</p>
                    <Button variant="outline" onClick={() => void query.refetch()}>
                        Retry
                    </Button>
                </div>
            )}
            {!query.isPending && !query.isError && items.length === 0 && (
                <EmptyState
                    icon={<History />}
                    title="No messages yet"
                    description="Link a phone and send a message, or wait for an inbound message."
                />
            )}
            <div className="grid gap-ui-sm">
                {items.map((message) => (
                    <MessageRow key={message.id} message={message} />
                ))}
            </div>
            {query.hasNextPage && (
                <Button
                    variant="outline"
                    className="mt-ui-sm"
                    disabled={query.isFetchingNextPage}
                    onClick={() => void query.fetchNextPage()}
                >
                    {query.isFetchingNextPage ? "Loading…" : "Load older messages"}
                </Button>
            )}
        </SectionCard>
    );
}
