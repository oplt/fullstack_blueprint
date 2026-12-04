import { CancelMessage, ResendMessage } from "./ResendMessage";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { History } from "lucide-react";
import { useState } from "react";

import { messagingApi, type Channel, type JobStatus, type Message, type Provider } from "@/api/messaging";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { FormGrid } from "@/components/ui/FormGrid";
import { SectionCard } from "@/components/Section";
import { queryKeys } from "@/lib/queryKeys";
import { EmptyState } from "@/components/Feedback";

import { DELIVERY_LABELS, errorText, safeCode, STATUS_LABELS, PROVIDER_LABELS } from "./messagingModel";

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

function MessageRow({ message, channel, userId }: { message: Message; channel?: Channel; userId: string }) {
    return (
        <article className="grid gap-1 border-b border-border pb-3">
            <div className="flex flex-wrap items-center gap-2">
                <Badge variant="outline">{PROVIDER_LABELS[message.provider]}</Badge>
                <Badge variant={statusVariant(message.status)}>{STATUS_LABELS[message.status]}</Badge>
                <span className="text-xs text-muted-foreground">
                    {message.direction} · {new Date(message.created_at).toLocaleString()}
                </span>
            </div>
            <p className="whitespace-pre-wrap break-words text-sm/5">{message.text}</p>
            {message.reply && (
                <p className="whitespace-pre-wrap break-words text-sm text-muted-foreground">AI: {message.reply}</p>
            )}
            {message.delivery_status && (
                <p className="text-xs text-muted-foreground">
                    Delivery: {DELIVERY_LABELS[message.delivery_status] ?? safeCode(message.delivery_status)}
                </p>
            )}
            {message.provider_accepted_at && (
                <p className="text-xs text-muted-foreground">
                    Accepted: {new Date(message.provider_accepted_at).toLocaleString()}
                </p>
            )}
            {message.delivered_at && (
                <p className="text-xs text-muted-foreground">
                    Delivered: {new Date(message.delivered_at).toLocaleString()}
                </p>
            )}
            {message.status === "uncertain" && (
                <p role="status">
                    Delivery could not be confirmed. Check the phone before explicitly sending a new message.
                </p>
            )}
            <ResendMessage message={message} channel={channel} userId={userId} />
            <CancelMessage message={message} userId={userId} />
            {message.error && <p className="text-xs text-muted-foreground">Error: {safeCode(message.error)}</p>}
        </article>
    );
}

// eslint-disable-next-line complexity
export function MessagingHistory({ userId }: { userId: string }) {
    const [direction, setDirection] = useState<"inbound" | "outbound" | "">("");
    const [delivery, setDelivery] = useState<"accepted" | "delivered" | "read" | "failed" | "uncertain" | "">("");
    const [installationId, setInstallationId] = useState("");
    const channels = useQuery({
        queryKey: queryKeys.messaging.channels(userId),
        queryFn: ({ signal }) => messagingApi.channels(signal),
    });
    const [provider, setProvider] = useState<Provider | "">("");
    const [status, setStatus] = useState<JobStatus | "">("");
    const filters = {
        direction: direction || undefined,
        delivery_status: delivery || undefined,
        installation_id: installationId || undefined,
        provider: provider || undefined,
        status: status || undefined,
        limit: 20,
    };
    const head = useQuery({
        queryKey: [...queryKeys.messaging.messages(userId, filters), "head"],
        queryFn: ({ signal }) => messagingApi.messages(filters, signal),
        refetchInterval: 10_000,
        refetchIntervalInBackground: false,
    });
    const query = useInfiniteQuery({
        queryKey: [...queryKeys.messaging.messages(userId, filters), "older"],
        queryFn: ({ pageParam, signal }) =>
            messagingApi.messages(
                { ...filters, cursor: (pageParam as string | null) ?? head.data?.next_cursor },
                signal,
            ),
        initialPageParam: null as string | null,
        getNextPageParam: (page) => page.next_cursor,
        enabled: false,
    });
    const rows = [...(head.data?.items ?? []), ...(query.data?.pages.flatMap((page) => page.items) ?? [])];
    const items = rows.filter((item, index) => rows.findIndex((row) => row.id === item.id) === index);
    const hasOlder = query.data ? query.hasNextPage : Boolean(head.data?.next_cursor);
    return (
        <SectionCard
            title="Recent activity"
            description="Accepted means the provider accepted the message; it does not guarantee device delivery or read receipts."
        >
            <FormGrid columns="3" className="mb-3">
                <FormField
                    as="select"
                    label="Provider"
                    value={provider}
                    onChange={(event) => setProvider(event.target.value as Provider | "")}
                >
                    <option value="">All providers</option>
                    <option value="telegram">Telegram</option>
                    <option value="whatsapp">WhatsApp</option>
                </FormField>
                <FormField
                    as="select"
                    label="Status"
                    value={status}
                    onChange={(event) => setStatus(event.target.value as JobStatus | "")}
                >
                    <option value="">All statuses</option>
                    {STATUSES.map((value) => (
                        <option key={value} value={value}>
                            {STATUS_LABELS[value]}
                        </option>
                    ))}
                </FormField>
                <FormField
                    as="select"
                    label="Direction"
                    value={direction}
                    onChange={(event) => setDirection(event.target.value as typeof direction)}
                >
                    <option value="">All directions</option>
                    <option value="inbound">Inbound</option>
                    <option value="outbound">Outbound</option>
                </FormField>
                <FormField
                    as="select"
                    label="Delivery"
                    value={delivery}
                    onChange={(event) => setDelivery(event.target.value as typeof delivery)}
                >
                    <option value="">All delivery states</option>
                    {["accepted", "delivered", "read", "failed", "uncertain"].map((value) => (
                        <option key={value} value={value}>
                            {safeCode(value)}
                        </option>
                    ))}
                </FormField>
                <FormField
                    as="select"
                    label="Installation"
                    value={installationId}
                    onChange={(event) => setInstallationId(event.target.value)}
                >
                    <option value="">All installations</option>
                    {channels.data
                        ?.flatMap((channel) => channel.installations ?? [])
                        .map((item) => (
                            <option key={item.id} value={item.id}>
                                {item.label}
                            </option>
                        ))}
                </FormField>
            </FormGrid>
            {head.isPending && <p role="status">Loading activity…</p>}
            {(head.isError || query.isError) && (
                <div role="alert" className="grid gap-3">
                    <p>{errorText(head.error || query.error)}</p>
                    <Button variant="outline" onClick={() => void head.refetch()}>
                        Retry
                    </Button>
                </div>
            )}
            {!head.isPending && !(head.isError || query.isError) && items.length === 0 && (
                <EmptyState
                    icon={<History />}
                    title="No messages yet"
                    description="Link a phone and send a message, or wait for an inbound message."
                />
            )}
            <div className="grid gap-3">
                {items.map((message) => (
                    <MessageRow
                        key={message.id}
                        message={message}
                        channel={channels.data?.find((channel) => channel.provider === message.provider)}
                        userId={userId}
                    />
                ))}
            </div>
            {hasOlder && (
                <Button
                    variant="outline"
                    className="mt-3"
                    disabled={query.isFetchingNextPage}
                    onClick={() => void query.fetchNextPage()}
                >
                    {query.isFetchingNextPage ? "Loading…" : "Load older messages"}
                </Button>
            )}
        </SectionCard>
    );
}
