import { useState, type FormEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { listProjects } from "@/features/projects/api";
import { queryKeys } from "@/lib/queryKeys";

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

import type { MeetingAction, MeetingParticipant } from "./types";

// eslint-disable-next-line complexity
export function MeetingActionEditDialog({
    action,
    participants = [],
    busy,
    error,
    onOpenChange,
    onSave,
    onApprove,
}: {
    action: MeetingAction | null;
    participants?: MeetingParticipant[];
    busy?: boolean;
    error?: string;
    onOpenChange: (open: boolean) => void;
    onApprove?: () => void;
    onSave: (payload: {
        project_id?: string;
        reviewed: boolean;
        title: string;
        description: string | null;
        assignee_id: string | null;
        due_date: string | null;
        priority: "low" | "medium" | "high";
    }) => void;
}) {
    const [title, setTitle] = useState(action?.title ?? "");
    const initialProject =
        typeof action?.parameters_json?.project_id === "string" ? action.parameters_json.project_id : "";
    const [projectId, setProjectId] = useState(initialProject);
    const projects = useQuery({
        queryKey: [...queryKeys.projects.all, "action-editor"],
        queryFn: ({ signal }) => listProjects({ signal }),
        enabled: Boolean(action && action.action_type === "task.create"),
    });
    const [description, setDescription] = useState(action?.description ?? "");
    const [assignee, setAssignee] = useState(action?.assignee_id ?? "");
    const [dueDate, setDueDate] = useState(action?.due_date ?? "");
    const [priority, setPriority] = useState<"low" | "medium" | "high">(
        action?.priority === "low" || action?.priority === "high" ? action.priority : "medium",
    );

    const changed =
        projectId !== initialProject ||
        title !== (action?.title ?? "") ||
        description !== (action?.description ?? "") ||
        assignee !== (action?.assignee_id ?? "") ||
        dueDate !== (action?.due_date ?? "") ||
        priority !== (action?.priority ?? "medium");

    function submit(event: FormEvent) {
        event.preventDefault();
        if (!action) return;
        onSave({
            ...(projectId ? { project_id: projectId } : {}),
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
                            Save changes before approving. Saving invalidates previous approval. Approval allows a
                            separate Add task step.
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
                    {action?.action_type === "task.create" ? (
                        <label className="flex flex-col gap-1 text-sm/5">
                            <span className="font-medium">Project</span>
                            <NativeSelect
                                value={projectId}
                                onChange={(event) => setProjectId(event.currentTarget.value)}
                                disabled={projects.isPending || busy}
                            >
                                <option value="">Select a project</option>
                                {initialProject &&
                                !projects.data?.items.some((project) => project.id === initialProject) ? (
                                    <option value={initialProject}>Current project</option>
                                ) : null}
                                {projects.data?.items.map((project) => (
                                    <option key={project.id} value={project.id}>
                                        {project.name}
                                    </option>
                                ))}
                            </NativeSelect>
                            {projects.isError ? <span role="alert">Projects could not be loaded.</span> : null}
                        </label>
                    ) : null}
                    <label className="flex flex-col gap-1 text-sm/5">
                        <span className="font-medium">Description</span>
                        <Textarea
                            value={description}
                            rows={3}
                            onChange={(event) => setDescription(event.currentTarget.value)}
                        />
                    </label>
                    <label className="flex flex-col gap-1 text-sm/5">
                        <span className="font-medium">Assignee</span>
                        <NativeSelect value={assignee} onChange={(event) => setAssignee(event.currentTarget.value)}>
                            <option value="">Unresolved assignee</option>
                            {assignee && !participants.some((participant) => participant.user_id === assignee) ? (
                                <option value={assignee}>Current assignee</option>
                            ) : null}
                            {participants
                                .filter((participant) => participant.user_id && participant.identity_verified)
                                .map((participant) => (
                                    <option key={participant.id} value={participant.user_id!}>
                                        {participant.display_name}
                                    </option>
                                ))}
                        </NativeSelect>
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
                        {action?.status === "proposed" && onApprove ? (
                            <Button
                                type="button"
                                disabled={busy || changed || action.resolution_status !== "resolved"}
                                onClick={onApprove}
                            >
                                {action.action_type === "task.create" ? "Approve task" : "Approve proposal"}
                            </Button>
                        ) : null}
                        <Button type="submit" disabled={busy || !title.trim()}>
                            {busy ? "Saving…" : "Save proposal"}
                        </Button>
                    </DialogFooter>
                </form>
            </DialogContent>
        </Dialog>
    );
}
