import type { Channel, Message } from "@/api/messaging";

// Fail closed until the backend exposes an owner-scoped resend endpoint that
// checks the immutable original phone binding. Installation ID alone is not
// enough: a different phone can be linked to the same installation.
export function ResendMessage(_props: { message: Message; channel?: Channel; userId: string }) {
    if (_props.message.status !== "uncertain") return null;
    return (
        <p className="text-xs text-muted-foreground">
            Automatic and history-based resend are unavailable. Check the original phone before composing a new message.
        </p>
    );
}
