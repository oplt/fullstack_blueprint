import * as React from "react";
import { cn } from "@/lib/utils";
import { DayPicker, getDefaultClassNames, type DayButton, type Locale } from "react-day-picker";
import { Button, buttonVariants } from "@/components/ui/button";
import { ChevronLeftIcon, ChevronRightIcon, ChevronDownIcon } from "lucide-react";
function Calendar({
    className,
    classNames,
    showOutsideDays = true,
    captionLayout = "label",
    buttonVariant = "ghost",
    locale,
    formatters,
    components,
    ...props
}: React.ComponentProps<typeof DayPicker> & { buttonVariant?: React.ComponentProps<typeof Button>["variant"] }) {
    const defaults = getDefaultClassNames();
    return (
        <DayPicker
            showOutsideDays={showOutsideDays}
            className={cn(
                "ui-calendar group/calendar bg-background p-2 [--cell-radius:var(--radius-md)] [--cell-size:var(--calendar-date-cell-size)] in-data-[slot=card-content]:bg-transparent in-data-[slot=popover-content]:bg-transparent",
                className,
            )}
            captionLayout={captionLayout}
            locale={locale}
            formatters={{
                formatMonthDropdown: (date) => date.toLocaleString(locale?.code, { month: "short" }),
                ...formatters,
            }}
            classNames={{
                root: cn("w-fit", defaults.root),
                months: cn("relative flex flex-col gap-4 md:flex-row", defaults.months),
                month: cn("flex w-full flex-col gap-4", defaults.month),
                nav: cn("absolute inset-x-0 top-0 flex w-full items-center justify-between gap-1", defaults.nav),
                button_previous: cn(
                    buttonVariants({ variant: buttonVariant }),
                    "size-(--cell-size) p-0 select-none aria-disabled:opacity-50 min-h-0",
                    defaults.button_previous,
                ),
                button_next: cn(
                    buttonVariants({ variant: buttonVariant }),
                    "size-(--cell-size) p-0 select-none aria-disabled:opacity-50 min-h-0",
                    defaults.button_next,
                ),
                month_caption: cn(
                    "flex h-(--cell-size) w-full items-center justify-center px-(--cell-size)",
                    defaults.month_caption,
                ),
                dropdowns: cn(
                    "flex h-(--cell-size) w-full items-center justify-center gap-1.5 text-sm/5 font-medium",
                    defaults.dropdowns,
                ),
                dropdown_root: cn("relative rounded-(--cell-radius)", defaults.dropdown_root),
                dropdown: cn("absolute inset-0 bg-popover opacity-0", defaults.dropdown),
                caption_label: cn(
                    "text-sm/5 font-medium select-none",
                    captionLayout !== "label" &&
                        "flex items-center gap-1 rounded-(--cell-radius) [&>svg]:size-3.5 [&>svg]:text-muted-foreground",
                    defaults.caption_label,
                ),
                month_grid: cn("w-full border-collapse", defaults.month_grid),
                weekdays: cn("flex", defaults.weekdays),
                weekday: cn(
                    "flex-1 rounded-(--cell-radius) text-xs text-muted-foreground select-none",
                    defaults.weekday,
                ),
                week: cn("mt-2 flex w-full", defaults.week),
                week_number_header: cn("w-(--cell-size) select-none", defaults.week_number_header),
                week_number: cn("text-xs text-muted-foreground select-none", defaults.week_number),
                day: cn(
                    "group/day relative aspect-square h-full w-full rounded-(--cell-radius) p-0 text-center select-none [&:last-child[data-selected=true]_button]:rounded-r-(--cell-radius)",
                    props.showWeekNumber
                        ? "[&:nth-child(2)[data-selected=true]_button]:rounded-l-(--cell-radius)"
                        : "[&:first-child[data-selected=true]_button]:rounded-l-(--cell-radius)",
                    defaults.day,
                ),
                range_start: cn(
                    "relative isolate z-0 rounded-l-(--cell-radius) bg-muted after:absolute after:inset-y-0 after:right-0 after:w-4 after:bg-muted",
                    defaults.range_start,
                ),
                range_middle: cn("rounded-none", defaults.range_middle),
                range_end: cn(
                    "relative isolate z-0 rounded-r-(--cell-radius) bg-muted after:absolute after:inset-y-0 after:left-0 after:w-4 after:bg-muted",
                    defaults.range_end,
                ),
                today: cn(
                    "rounded-(--cell-radius) bg-muted text-foreground data-[selected=true]:rounded-none",
                    defaults.today,
                ),
                outside: cn("text-muted-foreground aria-selected:text-muted-foreground", defaults.outside),
                disabled: cn("text-muted-foreground opacity-50", defaults.disabled),
                hidden: cn("invisible", defaults.hidden),
                ...classNames,
            }}
            components={{
                Root: ({ className, rootRef, ...props }) => (
                    <div data-slot="calendar" ref={rootRef} className={cn(className)} {...props} />
                ),
                Chevron: ({ className, orientation, ...props }) => {
                    const Icon =
                        orientation === "left"
                            ? ChevronLeftIcon
                            : orientation === "right"
                              ? ChevronRightIcon
                              : ChevronDownIcon;
                    return <Icon className={cn("size-4", className)} {...props} />;
                },
                DayButton: (props) => <CalendarDayButton locale={locale} {...props} />,
                WeekNumber: ({ children, ...props }) => (
                    <td {...props}>
                        <div className="flex size-(--cell-size) items-center justify-center text-center">
                            {children}
                        </div>
                    </td>
                ),
                ...components,
            }}
            {...props}
        />
    );
}
function CalendarDayButton({
    className,
    day,
    modifiers,
    locale,
    ...props
}: React.ComponentProps<typeof DayButton> & { locale?: Partial<Locale> }) {
    const defaults = getDefaultClassNames();
    const ref = React.useRef<HTMLButtonElement>(null);
    React.useEffect(() => {
        if (modifiers.focused) ref.current?.focus();
    }, [modifiers.focused]);
    return (
        <Button
            ref={ref}
            variant="ghost"
            data-day={day.date.toLocaleDateString(locale?.code)}
            data-selected-single={
                modifiers.selected && !modifiers.range_start && !modifiers.range_end && !modifiers.range_middle
            }
            data-range-start={modifiers.range_start}
            data-range-end={modifiers.range_end}
            data-range-middle={modifiers.range_middle}
            className={cn(
                "relative isolate z-10 flex aspect-square size-auto w-full min-w-(--cell-size) flex-col gap-1 border-0 p-0 leading-none font-normal group-data-[focused=true]/day:relative group-data-[focused=true]/day:z-10 group-data-[focused=true]/day:border-ring group-data-[focused=true]/day:ring-[3px] group-data-[focused=true]/day:ring-ring/50 data-[range-end=true]:rounded-(--cell-radius) data-[range-end=true]:rounded-r-(--cell-radius) data-[range-end=true]:bg-primary data-[range-end=true]:text-primary-foreground data-[range-middle=true]:rounded-none data-[range-middle=true]:bg-muted data-[range-middle=true]:text-foreground data-[range-start=true]:rounded-(--cell-radius) data-[range-start=true]:rounded-l-(--cell-radius) data-[range-start=true]:bg-primary data-[range-start=true]:text-primary-foreground data-[selected-single=true]:bg-primary data-[selected-single=true]:text-primary-foreground dark:hover:text-foreground [&>span]:text-xs/4 [&>span]:opacity-70",
                defaults.day,
                className,
            )}
            {...props}
            type="button"
        />
    );
}
export { Calendar, CalendarDayButton };
