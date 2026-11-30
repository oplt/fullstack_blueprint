import FullCalendar, { type CalendarOptions, type CalendarRef, type DayCellInfo } from "@fullcalendar/react";
import { useEffect, useRef } from "react";
import "@fullcalendar/react/skeleton.css";
import { cn } from "@/lib/utils";

// FullCalendar owns event placement and interaction geometry. Static recipes live in index.css.
const getShortDayCellBottomClass = (info: DayCellInfo) => cn(!info.isNarrow && "min-h-px");
const dayRowCommonClasses: CalendarOptions = {
    listItemEventClass: (info) => cn("mb-px p-px rounded-sm", info.isNarrow ? "mx-px" : "mx-0.5"),
    listItemEventBeforeClass: (info) => cn("border-4", info.isNarrow ? "ms-0.5" : "ms-1"),
    listItemEventInnerClass: (info) => (info.isNarrow ? "py-px" : "py-0.5 text-xs"),
    listItemEventTimeClass: (info) =>
        cn("whitespace-nowrap overflow-hidden shrink-1", info.isNarrow ? "ps-0.5" : "ps-1"),
    listItemEventTitleClass: (info) =>
        cn("font-semibold whitespace-nowrap overflow-hidden shrink-100", info.isNarrow ? "px-0.5" : "px-1"),
    rowEventClass: (info) => cn(info.isStart && "ms-px", info.isEnd && "me-px"),
    rowEventInnerClass: (info) => (info.isNarrow ? "py-px" : "py-0.5"),
    rowMoreLinkClass: (info) =>
        cn(
            "mb-px border rounded-sm hover:bg-foreground/5",
            info.isNarrow ? "mx-px border-primary" : "mx-0.5 border-transparent",
        ),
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
            backgroundEventClass="ui-fc-background-event not-print:bg-(--calendar-event-background) print:bg-(--calendar-print-background) print:border-1 print:border-(--fc-event-color)"
            backgroundEventTitleClass={(info) =>
                cn("opacity-50 italic", info.isNarrow ? "px-1 py-1.5" : "px-2 py-2.5 text-xs")
            }
            listItemEventClass={(info) =>
                cn("items-center", info.isSelected ? "bg-foreground/5" : "hover:bg-foreground/5")
            }
            listItemEventBeforeClass="rounded-full border-(--fc-event-color)"
            listItemEventInnerClass="flex flex-row items-center"
            blockEventClass={(info) =>
                cn(
                    "ui-fc-block group relative border-transparent print:border-(--fc-event-color) bg-(--fc-event-color) hover:bg-(--calendar-event-hover) print:bg-(--calendar-print-background)",
                    info.isInteractive && "active:bg-(--calendar-event-active)",
                    !info.isSelected && info.isDragging && "text-fc-event-contrast-color",
                )
            }
            blockEventInnerClass="text-fc-event-contrast-color"
            blockEventTimeClass="whitespace-nowrap overflow-hidden"
            blockEventTitleClass="whitespace-nowrap overflow-hidden"
            rowEventClass={(info) =>
                cn(
                    "mb-px border-y",
                    info.isStart ? "border-s rounded-s-sm" : !info.isNarrow && "ms-2",
                    info.isEnd ? "border-e rounded-e-sm" : !info.isNarrow && "me-2",
                )
            }
            rowEventBeforeClass={(info) =>
                info.isStartResizable
                    ? cn(
                          info.isSelected
                              ? "absolute size-2 border border-(--fc-event-color) bg-background rounded-full top-1/2 -mt-1"
                              : "absolute hidden group-hover:block inset-y-0 w-2",
                          "-start-1",
                      )
                    : !info.isStart && !info.isNarrow
                      ? "absolute w-2 -top-px -bottom-px -start-2"
                      : ""
            }
            rowEventBeforeContent={(info) =>
                !info.isStart && !info.isNarrow ? (
                    filledRightTriangle("size-full rotate-180 [[dir=rtl]_&]:rotate-0 text-(--fc-event-color)")
                ) : (
                    <></>
                )
            }
            rowEventAfterClass={(info) =>
                info.isEndResizable
                    ? cn(
                          info.isSelected
                              ? "absolute size-2 border border-(--fc-event-color) bg-background rounded-full top-1/2 -mt-1"
                              : "absolute hidden group-hover:block inset-y-0 w-2",
                          "-end-1",
                      )
                    : !info.isEnd && !info.isNarrow
                      ? "absolute w-2 -top-px -bottom-px -end-2"
                      : ""
            }
            rowEventAfterContent={(info) =>
                !info.isEnd && !info.isNarrow ? (
                    filledRightTriangle("size-full [[dir=rtl]_&]:rotate-180 text-(--fc-event-color)")
                ) : (
                    <></>
                )
            }
            rowEventInnerClass={(info) =>
                cn("flex flex-row items-center", info.isNarrow ? "text-[0.6875rem] leading-[0.75rem]" : "text-xs")
            }
            rowEventTimeClass={(info) => cn("font-semibold shrink-1", info.isNarrow ? "ps-0.5" : "ps-1")}
            rowEventTitleClass={(info) => cn("shrink-100", info.isNarrow ? "px-0.5" : "px-1")}
            columnEventTitleSticky={false}
            columnEventClass={(info) =>
                cn(
                    "border-x ring ring-background",
                    info.isStart && "border-t rounded-t-sm",
                    info.isEnd && "mb-px border-b rounded-b-sm",
                )
            }
            columnEventBeforeClass={(info) =>
                cn(
                    info.isStartResizable && [
                        info.isSelected
                            ? "absolute size-2 border border-(--fc-event-color) bg-background rounded-full left-1/2 -ml-1"
                            : "absolute hidden group-hover:block inset-x-0 h-2",
                        "-top-1",
                    ],
                )
            }
            columnEventAfterClass={(info) =>
                cn(
                    info.isEndResizable && [
                        info.isSelected
                            ? "absolute size-2 border border-(--fc-event-color) bg-background rounded-full left-1/2 -ml-1"
                            : "absolute hidden group-hover:block inset-x-0 h-2",
                        "-bottom-1",
                    ],
                )
            }
            columnEventInnerClass={(info) =>
                cn(
                    "flex",
                    info.isShort
                        ? "flex-row items-center p-1 gap-1"
                        : ["flex-col", info.isNarrow ? "px-1 py-0.5" : "px-2 py-1"],
                    info.isShort || info.isNarrow ? "text-[0.6875rem] leading-[0.75rem]" : "text-xs",
                )
            }
            columnEventTimeClass={(info) =>
                cn("order-1 shrink-100", !info.isShort && (info.isNarrow ? "pb-0.5" : "pb-1"))
            }
            columnEventTitleClass={(info) => cn("shrink-1", !info.isShort && (info.isNarrow ? "py-0.5" : "py-1"))}
            moreLinkClass="focus-visible:outline-3 outline-ring/50"
            moreLinkInnerClass="whitespace-nowrap overflow-hidden"
            columnMoreLinkClass="mb-px border border-transparent print:border-(--calendar-print-foreground) rounded-sm bg-(--calendar-more-link-background) hover:bg-(--calendar-more-link-hover) print:bg-(--calendar-print-background) ring ring-background"
            columnMoreLinkInnerClass={(info) =>
                info.isNarrow
                    ? "p-0.5 text-[length:var(--calendar-compact-font-size)] leading-[var(--calendar-compact-line-height)]"
                    : "p-1 text-xs"
            }
            dayHeaderAlign="center"
            dayHeaderClass={(info) =>
                cn(
                    "justify-center",
                    info.isMajor && "border border-foreground/20",
                    info.isDisabled && !info.inPopover && "bg-foreground/3",
                )
            }
            dayHeaderInnerClass="group mt-2 mx-2 flex flex-col items-center outline-none"
            dayHeaderContent={(info) => (
                <>
                    {info.weekdayText && (
                        <div className="text-xs uppercase text-muted-foreground">{info.weekdayText}</div>
                    )}
                    {info.dayNumberText && (
                        <div
                            className={cn(
                                "m-0.5 rounded-full flex flex-row items-center justify-center",
                                info.isNarrow ? "size-7 text-base" : "size-8 text-lg",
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
                cn("flex flex-row", info.isNarrow ? "justify-end min-h-px" : "justify-center min-h-0.5")
            }
            dayCellTopInnerClass={(info) =>
                cn(
                    "flex flex-row items-center justify-center whitespace-nowrap rounded-full",
                    info.isNarrow ? "m-px h-5" : "m-1.5 h-6 text-sm",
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
            popoverClass="border rounded-md overflow-hidden shadow-overlay m-1 bg-popover text-popover-foreground pointer-events-auto min-w-60"
            popoverCloseClass="group absolute top-2 end-2 size-8 rounded-full items-center justify-center hover:bg-foreground/5 focus-visible:outline-3 outline-ring/50"
            dayLaneClass={(info) =>
                cn("border", info.isMajor && "border-foreground/20", info.isDisabled && "bg-foreground/3")
            }
            dayLaneInnerClass={(info) => (info.isStack ? "m-1" : info.isNarrow ? "mx-px" : "ms-0.5 me-[2.5%]")}
            slotLaneClass={(info) => cn("border", info.isMinor && "border-dotted")}
            listDayFormat={{ day: "numeric" }}
            listDayAltFormat={{ month: "short", weekday: "short", forceCommas: true }}
            listDayClass={(info) => cn(!info.isLast && "border-b", "flex flex-row items-start")}
            listDayHeaderClass="p-2 shrink-0 w-1/3 max-w-44 min-h-9 flex flex-row items-center gap-2"
            listDayHeaderInnerClass={(info) =>
                cn(
                    !info.level
                        ? [
                              "h-9 rounded-full flex flex-row items-center text-lg",
                              info.text === info.dayNumberText ? "w-9 justify-center" : "px-3",
                              info.isToday
                                  ? [
                                        "bg-chart-1/50",
                                        info.hasNavLink &&
                                            "hover:bg-chart-1/60 focus-visible:outline-3 outline-ring/50",
                                    ]
                                  : info.hasNavLink && "hover:bg-foreground/5",
                          ]
                        : ["text-xs uppercase text-muted-foreground", info.hasNavLink && "hover:underline"],
                )
            }
            listDayBodyClass="grow min-w-0 py-2 gap-1"
            singleMonthClass={(info) =>
                cn(info.multiMonthColumns > 1 && "m-4", info.multiMonthColumns === 1 && !info.isLast && "border-b")
            }
            singleMonthHeaderClass={(info) =>
                cn(info.multiMonthColumns > 1 ? "pb-2" : "py-1 border-b bg-background", "items-center")
            }
            singleMonthHeaderInnerClass={(info) =>
                cn("px-3 py-1 rounded-full text-base font-semibold", info.hasNavLink && "hover:bg-foreground/5")
            }
            tableHeaderClass="bg-background"
            fillerClass={(info) => cn("opacity-50 border", info.inTableHeader && "border-transparent")}
            dayNarrowWidth={100}
            dayHeaderRowClass="border"
            dayRowClass="border"
            navLinkClass="focus-visible:outline-3 outline-ring/50"
            inlineWeekNumberClass={(info) =>
                cn(
                    "absolute flex flex-row items-center whitespace-nowrap bg-foreground/10",
                    info.isNarrow
                        ? "top-0.5 start-0 my-px h-4 pe-1 rounded-e-full"
                        : "top-1.5 start-1 h-6 px-2 rounded-full text-sm",
                    info.hasNavLink && "hover:bg-foreground/20 focus-visible:outline-3 outline-ring/50",
                )
            }
            nonBusinessHoursClass="bg-foreground/3"
            highlightClass="bg-chart-1/20"
            nowIndicatorLineClass="-m-px border-1 border-destructive"
            nowIndicatorDotClass="-m-[6px] border-6 border-destructive size-0 rounded-full ring-2 ring-background"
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
                    tableBodyClass: (info) => cn(info.multiMonthColumns > 1 && "border rounded-sm overflow-hidden"),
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
                            "ms-1 my-2 flex flex-row items-center rounded-full bg-foreground/10",
                            info.options.dayMinWidth !== undefined && "me-1",
                            info.isNarrow ? "h-5 px-1.5 text-xs" : "h-6 px-2 text-sm",
                            info.hasNavLink && "hover:bg-foreground/20 focus-visible:outline-3 outline-ring/50",
                        ),
                    allDayHeaderClass: "items-center justify-end",
                    allDayHeaderInnerClass: (info) =>
                        cn("m-2 text-end", info.isNarrow ? "text-[0.6875rem] leading-[0.75rem]" : "text-sm/5"),
                    allDayDividerClass: "border-b",
                    slotHeaderClass: (info) => cn("w-2 self-end justify-end border", info.isMinor && "border-dotted"),
                    slotHeaderInnerClass: (info) =>
                        cn(
                            "relative ms-2 me-3 my-2",
                            info.isNarrow ? "-top-4" : "-top-5 text-sm",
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
