import type { ReactNode } from "react";
import { MoreVertical } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuItem,
    DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Tabs, TabsList, TabsPanel, TabsTrigger } from "@/components/ui/tabs";
import { cn } from "@/lib/utils";

type PageWidth = "compact" | "readable" | "default" | "wide" | "full";

type PageShellProps = {
    children: ReactNode;
    width?: PageWidth;
    dense?: boolean;
    className?: string;
};

const shellWidthClass: Record<PageWidth, string> = {
    compact: "max-w-compact",
    readable: "max-w-readable",
    default: "max-w-default",
    wide: "max-w-wide",
    full: "max-w-none",
};

export function PageShell({ children, width = "default", dense = false, className }: PageShellProps) {
    return (
        <div className={cn("relative w-full", className)}>
            <div
                className={cn(
                    "@container/page-content mx-auto flex w-full min-w-0 flex-col gap-[var(--layout-gap,0.75rem)]",
                    dense ? "[--layout-gap:0.5rem]" : "[--layout-gap:0.75rem]",
                    shellWidthClass[width],
                )}
                data-width={width}
                data-density={dense ? "dense" : "default"}
                data-slot="page-content"
            >
                {children}
            </div>
        </div>
    );
}

type PageHeaderOverflowItem = { id: string; label: ReactNode; onClick: () => void; disabled?: boolean };
type PageHeaderProps = {
    title: ReactNode;
    description?: ReactNode;
    status?: ReactNode;
    primaryAction?: ReactNode;
    secondaryActions?: ReactNode;
    overflowItems?: PageHeaderOverflowItem[];
    actions?: ReactNode;
    icon?: ReactNode;
    dense?: boolean;
    className?: string;
};

function HeaderActions({ primaryAction, secondaryActions, actions, overflowItems = [] }: PageHeaderProps) {
    if (!primaryAction && !secondaryActions && !actions && !overflowItems.length) return null;
    return (
        <div className="flex flex-wrap items-center gap-2 shrink-0 justify-start sm:justify-end">
            {secondaryActions}
            {actions}
            {primaryAction}
            {overflowItems.length > 0 && (
                <DropdownMenu>
                    <DropdownMenuTrigger render={<Button variant="ghost" aria-label="More actions" />}>
                        <MoreVertical className="size-4" />
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                        {overflowItems.map((item) => (
                            <DropdownMenuItem
                                nativeButton
                                render={<button type="button" />}
                                key={item.id}
                                onClick={item.onClick}
                                disabled={item.disabled}
                                className="w-full"
                            >
                                {item.label}
                            </DropdownMenuItem>
                        ))}
                    </DropdownMenuContent>
                </DropdownMenu>
            )}
        </div>
    );
}

export function PageHeader(props: PageHeaderProps) {
    const { title, description, status, icon, dense, className } = props;
    return (
        <header
            className={cn("mb-1 flex min-w-0 flex-col justify-between gap-2 sm:flex-row sm:items-start", className)}
        >
            <div className="flex min-w-0 items-start gap-3">
                {icon && <span className="mt-1 flex shrink-0 text-primary">{icon}</span>}
                <div className="min-w-0">
                    <h1
                        className={
                            dense
                                ? "text-xl/7 tracking-[-0.4px] font-semibold"
                                : "text-2xl/8 tracking-[-0.48px] font-semibold"
                        }
                    >
                        {title}
                    </h1>
                    {description && <p className="mt-1 max-w-3xl text-sm text-muted-foreground">{description}</p>}
                    {status && <div className="mt-2">{status}</div>}
                </div>
            </div>
            <HeaderActions {...props} />
        </header>
    );
}

type LayoutGap = "xxs" | "xs" | "sm" | "md" | "lg" | "xl";

const verticalGap: Record<LayoutGap, string> = {
    xxs: "gap-1",
    xs: "gap-2",
    sm: "gap-3",
    md: "gap-4",
    lg: "gap-6",
    xl: "gap-8",
};

const horizontalGap: Record<LayoutGap, string> = verticalGap;

type StackProps = {
    children: ReactNode;
    gap?: LayoutGap;
    as?: "div" | "section" | "article";
    className?: string;
};

/** Vertical composition using the shared spacing scale. */
export function Stack({ children, gap = "md", as: Component = "div", className }: StackProps) {
    return <Component className={cn("flex min-w-0 flex-col", verticalGap[gap], className)}>{children}</Component>;
}

type InlineProps = {
    children: ReactNode;
    gap?: LayoutGap;
    align?: "start" | "center" | "end" | "stretch";
    justify?: "start" | "center" | "end" | "between";
    wrap?: boolean;
    as?: "div" | "span" | "section";
    className?: string;
};

const inlineAlign = {
    start: "items-start",
    center: "items-center",
    end: "items-end",
    stretch: "items-stretch",
} as const;
const inlineJustify = {
    start: "justify-start",
    center: "justify-center",
    end: "justify-end",
    between: "justify-between",
} as const;

/** Horizontal composition with optional wrapping. */
export function Inline({
    children,
    gap = "xs",
    align = "center",
    justify = "start",
    wrap = true,
    as: Component = "div",
    className,
}: InlineProps) {
    return (
        <Component
            className={cn(
                "flex min-w-0",
                wrap ? "flex-wrap" : "flex-nowrap",
                inlineAlign[align],
                inlineJustify[justify],
                horizontalGap[gap],
                className,
            )}
        >
            {children}
        </Component>
    );
}

type ActionBarProps = {
    children: ReactNode;
    align?: "start" | "end" | "between";
    className?: string;
};

/** Standard save/cancel/delete/submit placement. */
export function ActionBar({ children, align = "end", className }: ActionBarProps) {
    return (
        <div className={cn("flex min-w-0 flex-wrap items-center gap-3", inlineJustify[align], className)}>
            {children}
        </div>
    );
}

type PageToolbarProps = {
    children: ReactNode;
    "aria-label"?: string;
    className?: string;
};

/** Shared action/filter row for page-level controls. */
export function PageToolbar({ children, className, ...props }: PageToolbarProps) {
    return (
        <div
            data-slot="page-toolbar"
            className={cn("flex flex-wrap items-center gap-2 min-w-0 justify-end", className)}
            {...props}
        >
            {children}
        </div>
    );
}

type PageTabItem<T extends string = string> = { value: T; label: ReactNode; disabled?: boolean };
type PageTabsProps<T extends string = string> = {
    value: T;
    onChange: (value: T) => void;
    tabs: PageTabItem<T>[];
    ariaLabel?: string;
    className?: string;
    children?: ReactNode;
};

export function PageTabs<T extends string = string>({
    value,
    onChange,
    tabs,
    ariaLabel = "Page sections",
    className,
    children,
}: PageTabsProps<T>) {
    return (
        <Tabs
            value={value}
            onValueChange={(nextValue) => {
                const nextTab = tabs.find((tab) => tab.value === nextValue);
                if (nextTab && !nextTab.disabled) onChange(nextTab.value);
            }}
            className={cn("mb-1 w-full min-w-0", className)}
        >
            <TabsList
                variant="line"
                aria-label={ariaLabel}
                className="max-w-full overflow-x-auto border-b border-border"
            >
                {tabs.map((tab) => (
                    <TabsTrigger
                        key={tab.value}
                        value={tab.value}
                        disabled={tab.disabled}
                        className="shrink-0 px-3 py-2"
                    >
                        {tab.label}
                    </TabsTrigger>
                ))}
            </TabsList>
            {children}
        </Tabs>
    );
}

export { TabsPanel };
