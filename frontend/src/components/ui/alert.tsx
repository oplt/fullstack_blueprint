import { cva, type VariantProps } from "class-variance-authority";
import type { ComponentProps } from "react";
import { cn } from "@/lib/utils";

const alertVariants = cva("grid gap-1 rounded-md border p-3 text-sm/5", {
    variants: {
        variant: {
            default: "border-border bg-card text-foreground",
            information: "border-information/40 status-info",
            success: "border-success/40 status-success",
            warning: "border-warning/40 status-warning",
            destructive: "border-destructive/40 border border-destructive/30 bg-destructive-soft text-destructive-deep",
        },
    },
    defaultVariants: { variant: "default" },
});

function Alert({
    className,
    variant,
    role = "alert",
    ...props
}: ComponentProps<"div"> & VariantProps<typeof alertVariants>) {
    return (
        <div
            data-slot="alert"
            data-variant={variant ?? "default"}
            role={role}
            className={cn(alertVariants({ variant }), className)}
            {...props}
        />
    );
}

function AlertTitle({ className, ...props }: ComponentProps<"div">) {
    return (
        <div data-slot="alert-title" className={cn("text-sm/5 tracking-[-0.28px] font-medium", className)} {...props} />
    );
}

function AlertDescription({ className, ...props }: ComponentProps<"div">) {
    return <div data-slot="alert-description" className={cn("text-sm/5", className)} {...props} />;
}

export { Alert, AlertDescription, AlertTitle };
