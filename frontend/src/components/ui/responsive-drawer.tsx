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
                <DialogPrimitive.Backdrop className="ui-modal-backdrop ui-responsive-drawer-backdrop" />
                <DialogPrimitive.Popup data-side={side} className={cn("ui-responsive-drawer", className)}>
                    <div className="flex shrink-0 items-center justify-between gap-ui-md border-b border-border p-ui-lg">
                        <div className="min-w-0">
                            <DialogPrimitive.Title className="ui-dialog-title">{title}</DialogPrimitive.Title>
                            {description && (
                                <DialogPrimitive.Description className="ui-dialog-description mt-ui-xxs">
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
                    <div className="min-h-0 flex-1 overflow-y-auto p-ui-lg">{children}</div>
                </DialogPrimitive.Popup>
            </DialogPrimitive.Portal>
            <AlertDialog open={pendingClose} onOpenChange={setPendingClose}>
                <AlertDialogContent>
                    <AlertDialogTitle>Discard unsaved changes?</AlertDialogTitle>
                    <AlertDialogDescription>
                        {discardMessage ?? "You have unsaved changes that will be lost if you close this panel."}
                    </AlertDialogDescription>
                    <div className="ui-dialog-footer" data-slot="dialog-footer">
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
