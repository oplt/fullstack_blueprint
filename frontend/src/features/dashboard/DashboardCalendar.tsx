import { Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ResponsiveDrawer } from "@/components/ui/responsive-drawer";
import { SectionCard } from "@/components/Section";
import { QueryErrorAlert } from "@/components/ui/QueryBoundary";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { formatDateOnly } from "@/lib/formatters";
import { CalendarCanvas } from "../calendar/CalendarCanvas";
import { CalendarItemDrawer } from "../calendar/CalendarItemDrawer";
import type { DashboardCalendarProps } from "@/features/calendar/calendarDisplay";
import { useDashboardCalendar } from "../calendar/useDashboardCalendar";

export function DashboardCalendar(props: DashboardCalendarProps) {
    const model = useDashboardCalendar(props);

    return (
        <div className="flex h-full min-h-0 flex-col gap-4">
            <SectionCard
                title="Calendar"
                description="Click on a day to add an event."
                className={props.className}
                contentClassName={props.contentClassName}
                action={
                    <TooltipProvider>
                        <Tooltip>
                            <TooltipTrigger
                                render={
                                    <Button
                                        variant="ghost"
                                        size="icon"
                                        type="button"
                                        aria-label="Add event"
                                        onClick={model.openNewItem}
                                    />
                                }
                            >
                                <Plus aria-hidden="true" />
                            </TooltipTrigger>
                            <TooltipContent>Add event</TooltipContent>
                        </Tooltip>
                    </TooltipProvider>
                }
            >
                {model.calendarError ? (
                    <QueryErrorAlert
                        error={model.calendarError}
                        fallback="Failed to load calendar items."
                        onRetry={model.retryCalendar}
                    />
                ) : null}
                <CalendarCanvas model={model} />
            </SectionCard>
            <ResponsiveDrawer
                open={model.drawerOpen}
                onOpenChange={model.setDrawerOpen}
                side="right"
                bodyClassName="p-4"
                title={model.selectedDateKey ? formatDateOnly(model.selectedDateKey) : "New calendar item"}
                description="Add an event, appointment, or a real task due on this day."
            >
                <CalendarItemDrawer m={model} />
            </ResponsiveDrawer>
        </div>
    );
}
