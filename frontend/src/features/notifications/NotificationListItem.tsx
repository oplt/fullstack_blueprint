import type { Notification } from "@/features/notifications/api";
import { formatDateTime, humanizeKey } from "@/lib/formatters";
import { AdvancedSettings } from "../../components/ui/AdvancedSettings";
import { Button } from "../../components/ui/button";
type NotificationListItemProps = {
    notification: Notification;
    variant?: "compact" | "detailed";
    onMarkRead?: (id: string) => void;
    isMarkingRead?: boolean;
};
function MarkReadAction({
    notification,
    onMarkRead,
    isMarkingRead,
}: Pick<NotificationListItemProps, "notification" | "onMarkRead" | "isMarkingRead">) {
    if (notification.is_read || !onMarkRead) return null;
    return (
        <Button
            className="mt-3"
            variant="outline"
            disabled={isMarkingRead}
            onClick={() => onMarkRead(notification.id)}
            type="button"
        >
            {isMarkingRead ? "Saving..." : "Mark as read"}
        </Button>
    );
}
export function NotificationListItem({
    notification,
    variant = "detailed",
    onMarkRead,
    isMarkingRead = false,
}: NotificationListItemProps) {
    const compact = variant === "compact";
    const label =
        (notification.is_read ? "Read" : "Unread") +
        " notification: " +
        notification.title +
        ". " +
        (notification.body ?? "") +
        " Sent " +
        formatDateTime(notification.created_at) +
        ".";
    return (
        <article
            role="article"
            aria-label={label.trim()}
            className={compact ? "rounded-lg px-4 py-3" : "rounded-xl border border-border bg-card px-4 py-4"}
        >
            <div className="flex min-w-0 flex-col justify-between gap-3 sm:flex-row">
                <div className="min-w-0">
                    <div className="mb-1 flex flex-wrap items-center gap-2">
                        <h3 className="break-words text-sm/5 font-semibold">{notification.title}</h3>
                        {!compact ? (
                            <span className="rounded-full border border-border px-2 py-0.5 text-xs/4">
                                {humanizeKey(notification.type)}
                            </span>
                        ) : null}
                        {!notification.is_read ? (
                            <span className="rounded-full bg-primary px-2 py-0.5 text-xs/4 text-primary-foreground">
                                New
                            </span>
                        ) : null}
                    </div>
                    {notification.body ? (
                        notification.body.length > 280 ? (
                            <div className="flex min-w-0 flex-col gap-1">
                                <p className="line-clamp-3 break-words text-sm/5 text-muted-foreground">
                                    {notification.body}
                                </p>
                                <AdvancedSettings title="Full notification">
                                    <p className="whitespace-pre-wrap break-words pt-2 text-sm/5 text-muted-foreground">
                                        {notification.body}
                                    </p>
                                </AdvancedSettings>
                            </div>
                        ) : (
                            <p className="break-words text-sm/5 text-muted-foreground">{notification.body}</p>
                        )
                    ) : null}
                </div>
                <time className="whitespace-nowrap text-xs/4 text-muted-foreground">
                    {formatDateTime(notification.created_at)}
                </time>
            </div>
            <MarkReadAction notification={notification} onMarkRead={onMarkRead} isMarkingRead={isMarkingRead} />
        </article>
    );
}
