import type { Notification } from "@/features/notifications/api";
import { formatDateTime, humanizeKey } from "@/lib/formatters";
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
            className="mt-ui-sm"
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
            className={
                compact ? "rounded-lg px-ui-md py-ui-sm" : "rounded-xl border border-border bg-card px-ui-md py-ui-md"
            }
        >
            <div className="flex flex-col justify-between gap-ui-sm sm:flex-row">
                <div>
                    <div className="mb-1 flex flex-wrap items-center gap-ui-xs">
                        <h3 className="text-body-md font-semibold">{notification.title}</h3>
                        {!compact ? (
                            <span className="rounded-full border border-border px-ui-xs py-0.5 text-body-sm">
                                {humanizeKey(notification.type)}
                            </span>
                        ) : null}
                        {!notification.is_read ? (
                            <span className="rounded-full bg-primary px-ui-xs py-0.5 text-body-sm text-primary-foreground">
                                New
                            </span>
                        ) : null}
                    </div>
                    {notification.body ? (
                        <p className="text-body-md text-muted-foreground">{notification.body}</p>
                    ) : null}
                </div>
                <time className="whitespace-nowrap text-body-sm text-muted-foreground">
                    {formatDateTime(notification.created_at)}
                </time>
            </div>
            <MarkReadAction notification={notification} onMarkRead={onMarkRead} isMarkingRead={isMarkingRead} />
        </article>
    );
}
