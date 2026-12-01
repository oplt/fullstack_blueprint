import { DayItems } from "./DayItems";
import { CalendarItemForm } from "./CalendarItemForm";
import { QueryErrorAlert } from "@/components/ui/QueryBoundary";
import type { DashboardCalendarModel } from "./useDashboardCalendar";

export function CalendarItemDrawer({ m }: { m: DashboardCalendarModel }) {
    const items = m.selectedItemsQuery.data ?? [];

    return (
        <div className="flex flex-col gap-3">
            <section aria-label="Day agenda">
                <h3 className="mb-1 font-medium">Day agenda</h3>
                {m.selectedItemsQuery.isError ? (
                    <QueryErrorAlert
                        error={m.selectedItemsQuery.error}
                        fallback="Failed to load calendar items."
                        onRetry={() => void m.selectedItemsQuery.refetch()}
                    />
                ) : m.selectedItemsQuery.isLoading ? (
                    <p role="status" className="text-sm/5 text-muted-foreground">
                        Loading agenda…
                    </p>
                ) : items.length === 0 ? (
                    <p className="text-sm/5 text-muted-foreground">Nothing scheduled yet for this day.</p>
                ) : (
                    <DayItems items={items} />
                )}
            </section>
            <CalendarItemForm model={m} />
        </div>
    );
}
