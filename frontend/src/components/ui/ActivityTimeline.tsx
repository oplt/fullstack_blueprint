import { CheckCircle2, Circle, Clock3 } from "lucide-react";
export type ActivityItem = {
    id: string;
    title: string;
    description?: string;
    timestamp?: string;
    status?: "complete" | "active" | "pending";
};
export function ActivityTimeline({ items }: { items: ActivityItem[] }) {
    return (
        <ol aria-label="Activity timeline" className="ui-muted-captionline">
            {items.map((item) => (
                <li key={item.id} className="ui-activity-item">
                    <span className="ui-activity-icon" data-status={item.status}>
                        <span className="sr-only">
                            {item.status === "complete" ? "Complete" : item.status === "active" ? "Active" : "Pending"}
                        </span>
                        {item.status === "complete" ? (
                            <CheckCircle2 aria-hidden="true" />
                        ) : item.status === "active" ? (
                            <Clock3 aria-hidden="true" />
                        ) : (
                            <Circle aria-hidden="true" />
                        )}
                    </span>
                    <div className="min-w-0">
                        <p className="text-label-sm">{item.title}</p>
                        {item.description ? <p className="ui-muted-copy">{item.description}</p> : null}
                        {item.timestamp ? <time className="ui-muted-caption">{item.timestamp}</time> : null}
                    </div>
                </li>
            ))}
        </ol>
    );
}
