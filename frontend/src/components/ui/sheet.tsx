import type { ReactNode } from "react";
import { Dialog as DialogPrimitive } from "@base-ui/react/dialog";
import { cn } from "@/lib/utils";
function Sheet({
    open,
    onOpenChange,
    children,
}: {
    open: boolean;
    onOpenChange: (open: boolean) => void;
    children: ReactNode;
}) {
    return (
        <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
            {children}
        </DialogPrimitive.Root>
    );
}
function SheetContent({
    side = "right",
    title,
    description,
    className,
    children,
}: {
    side?: "left" | "right";
    title: string;
    description: string;
    className?: string;
    children: ReactNode;
}) {
    return (
        <DialogPrimitive.Portal>
            <DialogPrimitive.Backdrop className="fixed inset-0 isolate z-(--z-portal-stack) bg-overlay-background transition-opacity duration-(--motion-normal) ease-ui data-[starting-style]:opacity-0 data-[ending-style]:opacity-0 supports-backdrop-filter:backdrop-blur-xs md:hidden" />
            <DialogPrimitive.Popup
                data-side={side}
                className={cn(
                    "ui-modal fixed inset-y-0 z-(--z-portal-stack) flex w-72 max-w-full flex-col border-border bg-card shadow-overlay outline-none transition-transform duration-(--motion-slow) ease-ui md:hidden",
                    side === "left"
                        ? "left-0 border-r data-[starting-style]:-translate-x-full data-[ending-style]:-translate-x-full"
                        : "right-0 border-l data-[starting-style]:translate-x-full data-[ending-style]:translate-x-full",
                    className,
                )}
            >
                <DialogPrimitive.Title className="sr-only">{title}</DialogPrimitive.Title>
                <DialogPrimitive.Description className="sr-only">{description}</DialogPrimitive.Description>
                {children}
            </DialogPrimitive.Popup>
        </DialogPrimitive.Portal>
    );
}
export { Sheet, SheetContent };
