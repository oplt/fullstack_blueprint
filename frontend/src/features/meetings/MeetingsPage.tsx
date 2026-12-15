import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AudioLines, CalendarDays, Plus, Trash2 } from "lucide-react";

import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { PaginationControls } from "@/components/ui/pagination";
import {
    AlertDialog,
    AlertDialogClose,
    AlertDialogContent,
    AlertDialogDescription,
    AlertDialogTitle,
    AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { queryKeys } from "@/lib/queryKeys";

import { deleteMeeting, listMeetings } from "./api";
import { MeetingCreateDialog } from "./MeetingCreateDialog";

function dateLabel(value: string) {
    return new Date(value).toLocaleString();
}

export default function MeetingsPage() {
    const [creating, setCreating] = useState(false);
    const [page, setPage] = useState(0);
    const queryClient = useQueryClient();
    const meetings = useQuery({
        queryKey: [...queryKeys.meetings.all, page],
        queryFn: ({ signal }) => listMeetings({ limit: 50, offset: page * 50 }, { signal }),
    });
    const deletion = useMutation({
        mutationFn: deleteMeeting,
        onSuccess: async () => {
            await queryClient.invalidateQueries({ queryKey: queryKeys.meetings.all });
        },
    });

    return (
        <PageShell width="wide">
            <PageHeader
                title="Meetings"
                description="Record multi-speaker conversations, review transcript evidence and approve extracted actions."
                primaryAction={
                    <Button type="button" onClick={() => setCreating(true)}>
                        <Plus className="size-4" /> New meeting
                    </Button>
                }
            />
            <Stack>
                <SectionCard
                    title="Meeting history"
                    description="Passive recording and asynchronous analysis. The assistant never participates during recording."
                >
                    {deletion.isError && (
                        <p role="alert" className="mb-3 text-sm/5 text-destructive-deep">
                            This meeting could not be deleted. Stop or cancel an active recording first.
                        </p>
                    )}
                    {meetings.isPending ? (
                        <div className="flex flex-col gap-2">
                            <Skeleton className="h-16 w-full rounded-lg" />
                            <Skeleton className="h-16 w-full rounded-lg" />
                            <Skeleton className="h-16 w-full rounded-lg" />
                        </div>
                    ) : meetings.isError ? (
                        <p role="alert" className="text-sm/5 text-destructive-deep">
                            Meetings could not be loaded.
                        </p>
                    ) : meetings.data.items.length === 0 ? (
                        <p className="text-sm/5 text-muted-foreground">
                            No meetings yet. Create one to start recording.
                        </p>
                    ) : (
                        <ul className="flex flex-col gap-2">
                            {meetings.data.items.map((meeting) => (
                                <li
                                    key={meeting.id}
                                    className="flex min-w-0 flex-wrap items-center gap-3 rounded-lg border border-border p-3"
                                >
                                    <Link
                                        to={`/meetings/${encodeURIComponent(meeting.id)}`}
                                        className="flex min-w-0 flex-1 flex-wrap items-center gap-3 hover:bg-muted/40"
                                    >
                                        <AudioLines
                                            className="size-4 shrink-0 text-muted-foreground"
                                            aria-hidden="true"
                                        />
                                        <span className="min-w-0 flex-1 truncate font-medium">{meeting.title}</span>
                                        <Badge variant="outline">{meeting.status}</Badge>
                                        <span className="flex items-center gap-1 text-xs text-muted-foreground">
                                            <CalendarDays className="size-3.5" aria-hidden="true" />
                                            {dateLabel(meeting.created_at)}
                                        </span>
                                    </Link>
                                    <AlertDialog>
                                        <AlertDialogTrigger
                                            render={
                                                <Button
                                                    type="button"
                                                    variant="ghost"
                                                    size="icon-sm"
                                                    aria-label={`Delete ${meeting.title}`}
                                                    disabled={deletion.isPending || meeting.status === "recording"}
                                                />
                                            }
                                        >
                                            <Trash2 />
                                        </AlertDialogTrigger>
                                        <AlertDialogContent>
                                            <div className="flex flex-col gap-2">
                                                <AlertDialogTitle>Delete this meeting?</AlertDialogTitle>
                                                <AlertDialogDescription>
                                                    This permanently removes the meeting, transcript, analysis and
                                                    stored audio.
                                                </AlertDialogDescription>
                                            </div>
                                            <div className="flex justify-end gap-2">
                                                <AlertDialogClose render={<Button variant="outline" type="button" />}>
                                                    Cancel
                                                </AlertDialogClose>
                                                <AlertDialogClose
                                                    render={
                                                        <Button
                                                            type="button"
                                                            variant="destructive"
                                                            onClick={() => deletion.mutate(meeting.id)}
                                                        />
                                                    }
                                                >
                                                    Delete meeting
                                                </AlertDialogClose>
                                            </div>
                                        </AlertDialogContent>
                                    </AlertDialog>
                                </li>
                            ))}
                        </ul>
                    )}
                    {meetings.data && meetings.data.total > 50 && (
                        <PaginationControls
                            count={meetings.data.total}
                            page={page}
                            rowsPerPage={50}
                            onPageChange={setPage}
                        />
                    )}
                </SectionCard>
            </Stack>
            <MeetingCreateDialog open={creating} onOpenChange={setCreating} />
        </PageShell>
    );
}
