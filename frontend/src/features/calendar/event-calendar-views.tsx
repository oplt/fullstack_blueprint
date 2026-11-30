import FullCalendar, { type CalendarOptions, type CalendarRef, type DayCellInfo } from "@fullcalendar/react";
import { useEffect, useRef } from "react";
import "@fullcalendar/react/skeleton.css";
import { cn } from "@/lib/utils";

// FullCalendar owns event placement and interaction geometry. Static recipes live in index.css.
const getShortDayCellBottomClass = (info: DayCellInfo) => cn(!info.isNarrow && "min-h-px");
const dayRowCommonClasses: CalendarOptions = {
    listItemEventClass: (info) => cn("ui-fc-list-item", info.isNarrow ? "mx-px" : "mx-0.5"),
    listItemEventBeforeClass: (info) => cn("border-4", info.isNarrow ? "ms-0.5" : "ms-1"),
    listItemEventInnerClass: (info) => (info.isNarrow ? "ui-fc-list-inner-narrow" : "py-0.5 text-xs"),
    listItemEventTimeClass: (info) => cn("ui-fc-list-time", info.isNarrow ? "ps-0.5" : "ps-1"),
    listItemEventTitleClass: (info) => cn("ui-fc-list-title", info.isNarrow ? "px-0.5" : "px-1"),
    rowEventClass: (info) => cn(info.isStart && "ms-px", info.isEnd && "me-px"),
    rowEventInnerClass: (info) => (info.isNarrow ? "py-px" : "py-0.5"),
    rowMoreLinkClass: (info) => cn("ui-fc-row-more", info.isNarrow ? "ui-fc-row-more-narrow" : "ui-fc-row-more-wide"),
    rowMoreLinkInnerClass: (info) => (info.isNarrow ? "px-0.5 py-px" : "px-1 py-0.5"),
};
export type EventCalendarViewProps = CalendarOptions & { eventsRevision?: number } & Required<
        Pick<CalendarOptions, "popoverCloseContent">
    >;
export function EventCalendarViews({ views: userViews, eventsRevision, ...restOptions }: EventCalendarViewProps) {
    const calendarRef = useRef<CalendarRef>(null);
    const previousEventsRevision = useRef(eventsRevision);
    useEffect(() => {
        if (eventsRevision !== undefined && previousEventsRevision.current !== eventsRevision)
            calendarRef.current?.getApi().refetchEvents();
        previousEventsRevision.current = eventsRevision;
    }, [eventsRevision]);
    return (
        <FullCalendar
            ref={calendarRef}
            eventShortHeight={50}
            eventColor="var(--primary)"
            eventContrastColor="var(--primary-foreground)"
            eventClass={(info) =>
                cn(
                    "outline-ring/50",
                    info.isSelected
                        ? ["outline-3", info.isDragging ? "shadow-overlay" : "shadow-raised"]
                        : "focus-visible:outline-3",
                )
            }
            backgroundEventColor="var(--chart-3)"
            backgroundEventClass="ui-fc-background-event"
            backgroundEventTitleClass={(info) =>
                cn(
                    "ui-fc-background-title",
                    info.isNarrow ? "ui-fc-background-title-narrow" : "ui-fc-background-title-wide",
                )
            }
            listItemEventClass={(info) =>
                cn("items-center", info.isSelected ? "bg-foreground/5" : "hover:bg-foreground/5")
            }
            listItemEventBeforeClass="ui-fc-list-dot"
            listItemEventInnerClass="flex flex-row items-center"
            blockEventClass={(info) =>
                cn(
                    "group ui-fc-block",
                    info.isInteractive && "active:bg-(--calendar-event-active)",
                    !info.isSelected && info.isDragging && "ui-fc-block-dragging",
                )
            }
            blockEventInnerClass="ui-fc-block-inner"
            blockEventTimeClass="whitespace-nowrap overflow-hidden"
            blockEventTitleClass="whitespace-nowrap overflow-hidden"
            rowEventClass={(info) =>
                cn(
                    "ui-fc-row-event",
                    info.isStart ? "ui-fc-row-event-start" : !info.isNarrow && "ms-2",
                    info.isEnd ? "ui-fc-row-event-end" : !info.isNarrow && "me-2",
                )
            }
            rowEventBeforeClass={(info) =>
                info.isStartResizable
                    ? cn(info.isSelected ? "ui-fc-row-touch" : "ui-fc-row-pointer", "-start-1")
                    : !info.isStart && !info.isNarrow
                      ? "absolute w-2 -top-px -bottom-px -start-2"
                      : ""
            }
            rowEventBeforeContent={(info) =>
                !info.isStart && !info.isNarrow ? filledRightTriangle("ui-fc-triangle-start") : <></>
            }
            rowEventAfterClass={(info) =>
                info.isEndResizable
                    ? cn(info.isSelected ? "ui-fc-row-touch" : "ui-fc-row-pointer", "-end-1")
                    : !info.isEnd && !info.isNarrow
                      ? "absolute w-2 -top-px -bottom-px -end-2"
                      : ""
            }
            rowEventAfterContent={(info) =>
                !info.isEnd && !info.isNarrow ? filledRightTriangle("ui-fc-triangle-end") : <></>
            }
            rowEventInnerClass={(info) =>
                cn("flex flex-row items-center", info.isNarrow ? "ui-fc-text-compact" : "text-xs")
            }
            rowEventTimeClass={(info) => cn("ui-fc-row-time", info.isNarrow ? "ps-0.5" : "ps-1")}
            rowEventTitleClass={(info) => cn("shrink-100", info.isNarrow ? "px-0.5" : "px-1")}
            columnEventTitleSticky={false}
            columnEventClass={(info) =>
                cn(
                    "ui-fc-column-event",
                    info.isStart && "ui-fc-column-event-start",
                    info.isEnd && "ui-fc-column-event-end",
                )
            }
            columnEventBeforeClass={(info) =>
                cn(info.isStartResizable && [info.isSelected ? "ui-fc-column-touch" : "ui-fc-column-pointer", "-top-1"])
            }
            columnEventAfterClass={(info) =>
                cn(
                    info.isEndResizable && [
                        info.isSelected ? "ui-fc-column-touch" : "ui-fc-column-pointer",
                        "-bottom-1",
                    ],
                )
            }
            columnEventInnerClass={(info) =>
                cn(
                    "flex",
                    info.isShort
                        ? "ui-fc-column-short"
                        : ["flex-col", info.isNarrow ? "ui-fc-column-narrow" : "ui-fc-column-wide"],
                    info.isShort || info.isNarrow ? "ui-fc-text-compact" : "text-xs",
                )
            }
            columnEventTimeClass={(info) =>
                cn("order-1 shrink-100", !info.isShort && (info.isNarrow ? "pb-0.5" : "pb-1"))
            }
            columnEventTitleClass={(info) => cn("shrink-1", !info.isShort && (info.isNarrow ? "py-0.5" : "py-1"))}
            moreLinkClass="ui-fc-nav-focus"
            moreLinkInnerClass="whitespace-nowrap overflow-hidden"
            columnMoreLinkClass="ui-fc-column-more"
            columnMoreLinkInnerClass={(info) =>
                info.isNarrow
                    ? "p-0.5 text-[length:var(--calendar-compact-font-size)] leading-[var(--calendar-compact-line-height)]"
                    : "ui-fc-column-more-inner-wide"
            }
            dayHeaderAlign="center"
            dayHeaderClass={(info) =>
                cn(
                    "justify-center",
                    info.isMajor && "ui-fc-header-major",
                    info.isDisabled && !info.inPopover && "bg-foreground/3",
                )
            }
            dayHeaderInnerClass="group ui-fc-day-header-inner"
            dayHeaderContent={(info) => (
                <>
                    {info.weekdayText && <div className="ui-fc-weekday-label">{info.weekdayText}</div>}
                    {info.dayNumberText && (
                        <div
                            className={cn(
                                "ui-fc-day-header-number",
                                info.isNarrow ? "ui-fc-day-header-narrow" : "ui-fc-day-header-wide",
                                info.isToday
                                    ? ["bg-chart-1/50", info.hasNavLink && "group-hover:bg-chart-1/60"]
                                    : info.hasNavLink && "group-hover:bg-foreground/5",
                                info.hasNavLink && "group-focus-visible:outline-3 outline-ring/50",
                            )}
                        >
                            {info.dayNumberText}
                        </div>
                    )}
                </>
            )}
            dayCellClass={(info) =>
                cn("border", info.isMajor && "border-foreground/20", info.isDisabled && "bg-foreground/3")
            }
            dayCellTopClass={(info) =>
                cn("flex flex-row", info.isNarrow ? "ui-fc-cell-top-narrow" : "ui-fc-cell-top-wide")
            }
            dayCellTopInnerClass={(info) =>
                cn(
                    "ui-fc-cell-top-inner",
                    info.isNarrow ? "ui-fc-cell-inner-narrow" : "ui-fc-cell-inner-wide",
                    info.text === info.dayNumberText
                        ? info.isNarrow
                            ? "w-5"
                            : "w-6"
                        : info.isNarrow
                          ? "px-1"
                          : "px-2",
                    info.isToday
                        ? [
                              "bg-chart-1/50",
                              info.hasNavLink && "hover:bg-chart-1/60 focus-visible:outline-3 outline-ring/50",
                          ]
                        : info.hasNavLink && "hover:bg-foreground/5",
                    info.isOther && "text-muted-foreground",
                    info.monthText && "font-semibold",
                )
            }
            dayCellInnerClass={(info) => cn(info.inPopover && "p-2")}
            popoverFormat={{ day: "numeric", weekday: "short" }}
            popoverClass="ui-fc-popover"
            popoverCloseClass="group ui-fc-popover-close"
            dayLaneClass={(info) =>
                cn("border", info.isMajor && "border-foreground/20", info.isDisabled && "bg-foreground/3")
            }
            dayLaneInnerClass={(info) => (info.isStack ? "m-1" : info.isNarrow ? "mx-px" : "ui-fc-lane-wide")}
            slotLaneClass={(info) => cn("border", info.isMinor && "border-dotted")}
            listDayFormat={{ day: "numeric" }}
            listDayAltFormat={{ month: "short", weekday: "short", forceCommas: true }}
            listDayClass={(info) => cn(!info.isLast && "border-b", "flex flex-row items-start")}
            listDayHeaderClass="ui-fc-list-day-header"
            listDayHeaderInnerClass={(info) =>
                cn(
                    !info.level
                        ? [
                              "ui-fc-list-day-header-primary",
                              info.text === info.dayNumberText ? "ui-fc-list-day-number" : "px-3",
                              info.isToday
                                  ? [
                                        "bg-chart-1/50",
                                        info.hasNavLink &&
                                            "hover:bg-chart-1/60 focus-visible:outline-3 outline-ring/50",
                                    ]
                                  : info.hasNavLink && "hover:bg-foreground/5",
                          ]
                        : ["ui-fc-weekday-label", info.hasNavLink && "hover:underline"],
                )
            }
            listDayBodyClass="ui-fc-list-day-body"
            singleMonthClass={(info) =>
                cn(info.multiMonthColumns > 1 && "m-4", info.multiMonthColumns === 1 && !info.isLast && "border-b")
            }
            singleMonthHeaderClass={(info) =>
                cn(info.multiMonthColumns > 1 ? "pb-2" : "ui-fc-single-month-header", "items-center")
            }
            singleMonthHeaderInnerClass={(info) =>
                cn("ui-fc-single-month-title", info.hasNavLink && "hover:bg-foreground/5")
            }
            tableHeaderClass="bg-background"
            fillerClass={(info) => cn("ui-fc-filler", info.inTableHeader && "border-transparent")}
            dayNarrowWidth={100}
            dayHeaderRowClass="border"
            dayRowClass="border"
            navLinkClass="ui-fc-nav-focus"
            inlineWeekNumberClass={(info) =>
                cn(
                    "ui-fc-inline-week-number",
                    info.isNarrow ? "ui-fc-inline-week-narrow" : "ui-fc-inline-week-wide",
                    info.hasNavLink && "hover:bg-foreground/20 focus-visible:outline-3 outline-ring/50",
                )
            }
            nonBusinessHoursClass="bg-foreground/3"
            highlightClass="bg-chart-1/20"
            nowIndicatorLineClass="ui-fc-now-line"
            nowIndicatorDotClass="ui-fc-now-dot"
            views={{
                ...userViews,
                dayGrid: {
                    ...dayRowCommonClasses,
                    dayCellBottomClass: getShortDayCellBottomClass,
                    ...userViews?.dayGrid,
                },
                multiMonth: {
                    ...dayRowCommonClasses,
                    dayCellBottomClass: getShortDayCellBottomClass,
                    tableBodyClass: (info) => cn(info.multiMonthColumns > 1 && "ui-fc-multi-month-body"),
                    dayHeaderInnerClass: (info) => cn(!info.inPopover && "mb-2"),
                    dayHeaderDividerClass: (info) => cn(info.multiMonthColumns === 1 && "border-b"),
                    ...userViews?.multiMonth,
                },
                timeGrid: {
                    ...dayRowCommonClasses,
                    dayCellBottomClass: "min-h-4",
                    weekNumberHeaderClass: "items-center justify-end",
                    weekNumberHeaderInnerClass: (info) =>
                        cn(
                            "ui-fc-time-week-number",
                            info.options.dayMinWidth !== undefined && "me-1",
                            info.isNarrow ? "ui-fc-time-week-narrow" : "ui-fc-time-week-wide",
                            info.hasNavLink && "hover:bg-foreground/20 focus-visible:outline-3 outline-ring/50",
                        ),
                    allDayHeaderClass: "items-center justify-end",
                    allDayHeaderInnerClass: (info) =>
                        cn("ui-fc-all-day-header", info.isNarrow ? "ui-fc-text-compact" : "text-body-md"),
                    allDayDividerClass: "border-b",
                    slotHeaderClass: (info) => cn("ui-fc-slot-header", info.isMinor && "border-dotted"),
                    slotHeaderInnerClass: (info) =>
                        cn(
                            "ui-fc-slot-header-inner",
                            info.isNarrow ? "-top-4" : "ui-fc-slot-header-wide",
                            info.isFirst && "hidden",
                        ),
                    slotHeaderDividerClass: (info) =>
                        cn(
                            "border-e",
                            info.inTableHeader && info.options.dayMinWidth === undefined && "border-transparent",
                        ),
                    ...userViews?.timeGrid,
                },
            }}
            {...restOptions}
        />
    );
}
// Required geometric continuation marker, not a decorative icon.
function filledRightTriangle(className?: string) {
    return (
        <svg
            xmlns="http://www.w3.org/2000/svg"
            viewBox="0 0 800 2200"
            preserveAspectRatio="none"
            aria-hidden="true"
            focusable="false"
            className={className}
        >
            <polygon points="0,0 66,0 800,1100 66,2200 0,2200" fill="currentColor" />
        </svg>
    );
}
