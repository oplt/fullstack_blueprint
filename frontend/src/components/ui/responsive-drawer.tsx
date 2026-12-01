import { useState, type ReactNode } from "react";
import { Dialog as DialogPrimitive } from "@base-ui/react/dialog";
import { XIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
    AlertDialog,
    AlertDialogContent,
    AlertDialogDescription,
    AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import {
    directionalDrawerClass,
    directionalDrawerSideClass,
    overlayBackdropClass,
} from "@/components/ui/overlayStyles";
import { cn } from "@/lib/utils";

type ResponsiveDrawerProps = {
    open: boolean;
    onOpenChange: (open: boolean) => void;
    side?: "left" | "right";
    title: ReactNode;
    description?: ReactNode;
    /** When true, closing the drawer prompts before discarding unsaved changes. */
    dirty?: boolean;
    discardMessage?: string;
    className?: string;
    bodyClassName?: string;
    children: ReactNode;
};

export function ResponsiveDrawer({
    open,
    onOpenChange,
    side = "right",
    title,
    description,
    dirty = false,
    discardMessage,
    className,
    bodyClassName,
    children,
}: ResponsiveDrawerProps) {
    const [pendingClose, setPendingClose] = useState(false);

    function handleOpenChange(nextOpen: boolean) {
        if (!nextOpen && dirty) {
            setPendingClose(true);
            return;
        }
        onOpenChange(nextOpen);
    }

    return (
        <DialogPrimitive.Root open={open} onOpenChange={handleOpenChange}>
            <DialogPrimitive.Portal>
                <DialogPrimitive.Backdrop className={cn(overlayBackdropClass, "md:hidden")} />
                <DialogPrimitive.Popup
                    data-side={side}
                    className={cn(
                        "ui-modal",
                        directionalDrawerClass,
                        "w-full max-w-full md:w-112",
                        directionalDrawerSideClass[side],
                        className,
                    )}
                >
                    <div className="flex shrink-0 items-center justify-between gap-4 border-b border-border p-6">
                        <div className="min-w-0">
                            <DialogPrimitive.Title className="text-base/6 font-semibold">{title}</DialogPrimitive.Title>
                            {description && (
                                <DialogPrimitive.Description className="text-sm text-muted-foreground *:[a]:content-link mt-1">
                                    {description}
                                </DialogPrimitive.Description>
                            )}
                        </div>
                        <DialogPrimitive.Close
                            render={<Button variant="ghost" size="icon" aria-label="Close" type="button" />}
                        >
                            <XIcon />
                        </DialogPrimitive.Close>
                    </div>
                    <div className={cn("min-h-0 flex-1 overflow-y-auto p-6", bodyClassName)}>{children}</div>
                </DialogPrimitive.Popup>
            </DialogPrimitive.Portal>
            <AlertDialog open={pendingClose} onOpenChange={setPendingClose}>
                <AlertDialogContent>
                    <AlertDialogTitle>Discard unsaved changes?</AlertDialogTitle>
                    <AlertDialogDescription>
                        {discardMessage ?? "You have unsaved changes that will be lost if you close this panel."}
                    </AlertDialogDescription>
                    <div
                        className="flex flex-col-reverse gap-2 border-t border-border bg-muted/50 sm:flex-row sm:justify-end"
                        data-slot="dialog-footer"
                    >
                        <Button variant="outline" type="button" onClick={() => setPendingClose(false)}>
                            Keep editing
                        </Button>
                        <Button
                            variant="destructive"
                            type="button"
                            onClick={() => {
                                setPendingClose(false);
                                onOpenChange(false);
                            }}
                        >
                            Discard
                        </Button>
                    </div>
                </AlertDialogContent>
            </AlertDialog>
        </DialogPrimitive.Root>
    );
}
