import { AlertDialog as AlertDialogPrimitive } from "@base-ui/react/alert-dialog";
import { modalPopupTransitionClass, overlayBackdropClass } from "@/components/ui/overlayStyles";
import { cn } from "@/lib/utils";
function AlertDialog(props: AlertDialogPrimitive.Root.Props) {
    return <AlertDialogPrimitive.Root data-slot="alert-dialog" {...props} />;
}
function AlertDialogTrigger(props: AlertDialogPrimitive.Trigger.Props) {
    return <AlertDialogPrimitive.Trigger data-slot="alert-dialog-trigger" {...props} />;
}
function AlertDialogClose(props: AlertDialogPrimitive.Close.Props) {
    return <AlertDialogPrimitive.Close data-slot="alert-dialog-close" {...props} />;
}
function AlertDialogContent({ className, ...props }: AlertDialogPrimitive.Popup.Props) {
    return (
        <AlertDialogPrimitive.Portal>
            <AlertDialogPrimitive.Backdrop data-slot="alert-dialog-backdrop" className={overlayBackdropClass} />
            <AlertDialogPrimitive.Popup
                data-slot="alert-dialog-content"
                className={cn(
                    "ui-modal fixed top-1/2 left-1/2 z-(--z-portal-stack) grid max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] max-w-md -translate-x-1/2 -translate-y-1/2 gap-4 overflow-auto overlay-surface rounded-lg p-6 text-sm/5 outline-none",
                    modalPopupTransitionClass,
                    className,
                )}
                {...props}
            />
        </AlertDialogPrimitive.Portal>
    );
}
function AlertDialogTitle({ className, ...props }: AlertDialogPrimitive.Title.Props) {
    return (
        <AlertDialogPrimitive.Title
            data-slot="alert-dialog-title"
            className={cn("text-base/6 font-semibold", className)}
            {...props}
        />
    );
}
function AlertDialogDescription({ className, ...props }: AlertDialogPrimitive.Description.Props) {
    return (
        <AlertDialogPrimitive.Description
            data-slot="alert-dialog-description"
            className={cn("text-sm text-muted-foreground *:[a]:content-link", className)}
            {...props}
        />
    );
}
export {
    AlertDialog,
    AlertDialogClose,
    AlertDialogContent,
    AlertDialogDescription,
    AlertDialogTitle,
    AlertDialogTrigger,
};
