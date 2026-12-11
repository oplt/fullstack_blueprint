import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";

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
import { queryKeys } from "@/lib/queryKeys";

import { createMeeting } from "./api";

export function MeetingCreateDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
    const navigate = useNavigate();
    const queryClient = useQueryClient();
    const [title, setTitle] = useState("");
    const [language, setLanguage] = useState("");
    const [timezone, setTimezone] = useState("");
    const [error, setError] = useState("");
    const create = useMutation({
        mutationFn: () =>
            createMeeting({
                title: title.trim() || "Untitled meeting",
                language: language.trim() || undefined,
                timezone: timezone.trim() || undefined,
            }),
        onSuccess: async (meeting) => {
            await queryClient.invalidateQueries({ queryKey: queryKeys.meetings.all });
            onOpenChange(false);
            setTitle("");
            navigate(`/meetings/${encodeURIComponent(meeting.id)}`);
        },
        onError: () => setError("The meeting could not be created."),
    });

    function submit(event: FormEvent) {
        event.preventDefault();
        setError("");
        create.mutate();
    }

    return (
        <Dialog open={open} onOpenChange={onOpenChange}>
            <DialogContent>
                <form onSubmit={submit} className="flex flex-col gap-4">
                    <DialogHeader>
                        <DialogTitle>Create meeting</DialogTitle>
                        <DialogDescription>
                            Configure the meeting, then record the conversation. Recording consent and processing policy
                            are shown before capture begins.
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
                        <span className="font-medium">Language</span>
                        <Input
                            value={language}
                            maxLength={16}
                            placeholder="en"
                            onChange={(event) => setLanguage(event.currentTarget.value)}
                        />
                    </label>
                    <label className="flex flex-col gap-1 text-sm/5">
                        <span className="font-medium">Timezone (IANA)</span>
                        <Input
                            value={timezone}
                            maxLength={64}
                            placeholder="UTC"
                            onChange={(event) => setTimezone(event.currentTarget.value)}
                        />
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
                        <Button type="submit" disabled={create.isPending}>
                            {create.isPending ? "Creating…" : "Create meeting"}
                        </Button>
                    </DialogFooter>
                </form>
            </DialogContent>
        </Dialog>
    );
}
