import { useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";

import type { MeetingAction } from "./types";

// eslint-disable-next-line complexity
export function MeetingActionEditDialog({
    action,
    busy,
    error,
    onOpenChange,
    onSave,
}: {
    action: MeetingAction | null;
    busy?: boolean;
    error?: string;
    onOpenChange: (open: boolean) => void;
    onSave: (payload: {
        reviewed: boolean;
        title: string;
        description: string | null;
        assignee_id: string | null;
        due_date: string | null;
        priority: "low" | "medium" | "high";
    }) => void;
}) {
    const [title, setTitle] = useState(action?.title ?? "");
    const [description, setDescription] = useState(action?.description ?? "");
    const [assignee, setAssignee] = useState(action?.assignee_id ?? "");
    const [dueDate, setDueDate] = useState(action?.due_date ?? "");
    const [priority, setPriority] = useState<"low" | "medium" | "high">(
        action?.priority === "low" || action?.priority === "high" ? action.priority : "medium",
    );

    function submit(event: FormEvent) {
        event.preventDefault();
        if (!action) return;
        onSave({
            reviewed: true,
            title: title.trim(),
            description: description.trim() || null,
            assignee_id: assignee.trim() || null,
            due_date: dueDate || null,
            priority,
        });
    }

    return (
        <Dialog open={action !== null} onOpenChange={onOpenChange}>
            <DialogContent>
                <form onSubmit={submit} className="flex flex-col gap-3">
                    <DialogHeader>
                        <DialogTitle>Edit action proposal</DialogTitle>
                        <DialogDescription>
                            Saving any change increments the revision and invalidates the current approval.
                        </DialogDescription>
                    </DialogHeader>
                    <label className="flex flex-col gap-1 text-sm/5">
                        <span className="font-medium">Title</span>
                        <Input
                            value={title}
                            maxLength={255}
                            onChange={(event) => setTitle(event.currentTarget.value)}
                        />
                    </label>
                    <label className="flex flex-col gap-1 text-sm/5">
                        <span className="font-medium">Description</span>
                        <Textarea
                            value={description}
                            rows={3}
                            onChange={(event) => setDescription(event.currentTarget.value)}
                        />
                    </label>
                    <label className="flex flex-col gap-1 text-sm/5">
                        <span className="font-medium">Assignee user ID</span>
                        <Input value={assignee} onChange={(event) => setAssignee(event.currentTarget.value)} />
                    </label>
                    <label className="flex flex-col gap-1 text-sm/5">
                        <span className="font-medium">Deadline</span>
                        <Input
                            type="date"
                            value={dueDate}
                            onChange={(event) => setDueDate(event.currentTarget.value)}
                        />
                    </label>
                    <label className="flex flex-col gap-1 text-sm/5">
                        <span className="font-medium">Priority</span>
                        <NativeSelect
                            value={priority}
                            onChange={(event) => setPriority(event.currentTarget.value as "low" | "medium" | "high")}
                        >
                            <option value="low">Low</option>
                            <option value="medium">Medium</option>
                            <option value="high">High</option>
                        </NativeSelect>
                    </label>
                    {error ? (
                        <p role="alert" className="text-sm/5 text-destructive-deep">
                            {error}
                        </p>
                    ) : null}
                    <DialogFooter>
                        <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
                            Cancel
                        </Button>
                        <Button type="submit" disabled={busy || !title.trim()}>
                            {busy ? "Saving…" : "Save proposal"}
                        </Button>
                    </DialogFooter>
                </form>
            </DialogContent>
        </Dialog>
    );
}
