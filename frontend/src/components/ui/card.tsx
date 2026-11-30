import * as React from "react";
import { cn } from "@/lib/utils";

type CardProps = React.ComponentProps<"div"> & {
    as?: "div" | "section" | "article";
    size?: "default" | "lg" | "sm";
    variant?: "default" | "subtle" | "outlined" | "flat";
};

function Card({ className, as = "div", size = "default", variant = "default", ...props }: CardProps) {
    return React.createElement(as, {
        "data-slot": "card",
        "data-size": size,
        "data-variant": variant,
        className: cn(
            "ui-card group/card [--card-padding:0.75rem] rounded-md border border-border bg-card text-sm text-card-foreground flex min-w-0 flex-col gap-2 py-(--card-padding) has-data-[slot=card-footer]:pb-0 has-[>img:first-child]:pt-0 data-[size=sm]:gap-1 data-[size=sm]:[--card-padding:0.5rem] data-[size=lg]:rounded-lg data-[size=lg]:[--card-padding:1rem] data-[variant=subtle]:bg-muted/40 data-[variant=outlined]:bg-transparent data-[variant=flat]:border-0 data-[variant=flat]:bg-transparent data-[variant=flat]:[--card-padding:0px] *:[img:first-child]:rounded-t-md *:[img:last-child]:rounded-b-md group-data-[size=lg]/card:*:[img:first-child]:rounded-t-lg group-data-[size=lg]/card:*:[img:last-child]:rounded-b-lg",
            className,
        ),
        ...props,
    });
}

function CardHeader({ className, ...props }: React.ComponentProps<"div">) {
    return (
        <div
            data-slot="card-header"
            className={cn(
                "group/card-header @container/card-header grid auto-rows-min items-start gap-1 px-(--card-padding) has-data-[slot=card-action]:grid-cols-[1fr_auto] has-data-[slot=card-description]:grid-rows-[auto_auto] [.border-b]:pb-(--card-padding)",
                className,
            )}
            {...props}
        />
    );
}

function CardTitle({
    as: Component = "div",
    className,
    ...props
}: React.ComponentProps<"div"> & {
    as?: "div" | "h2" | "h3" | "h4" | "h5" | "h6";
}) {
    return (
        <Component
            data-slot="card-title"
            className={cn(
                "text-xl/7 tracking-[-0.4px] font-semibold group-data-[size=sm]/card:text-xs/4 group-data-[size=sm]/card:font-medium",
                className,
            )}
            {...props}
        />
    );
}

export function CardDescription({ className, ...props }: React.ComponentProps<"div">) {
    return <div data-slot="card-description" className={cn("text-sm text-muted-foreground", className)} {...props} />;
}

export function CardAction({ className, ...props }: React.ComponentProps<"div">) {
    return (
        <div
            data-slot="card-action"
            className={cn("col-start-2 row-span-2 row-start-1 self-start justify-self-end", className)}
            {...props}
        />
    );
}

function CardContent({ className, ...props }: React.ComponentProps<"div">) {
    return <div data-slot="card-content" className={cn("px-(--card-padding)", className)} {...props} />;
}

export function CardFooter({ className, ...props }: React.ComponentProps<"div">) {
    return (
        <div
            data-slot="card-footer"
            className={cn("flex items-center border-t border-border p-(--card-padding)", className)}
            {...props}
        />
    );
}

export { Card, CardHeader, CardTitle, CardContent };
