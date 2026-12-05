import { BadgeCheck, UserRound } from "lucide-react";

import { Badge } from "@/components/ui/badge";

import type { MeetingParticipant } from "./types";

export function MeetingParticipants({ participants }: { participants: MeetingParticipant[] }) {
    if (!participants.length) {
        return <p className="text-sm/5 text-muted-foreground">No participants have been mapped.</p>;
    }
    return (
        <ul className="flex flex-col gap-2" aria-label="Meeting participants">
            {participants.map((participant) => (
                <li key={participant.id} className="flex min-w-0 items-center gap-2 text-sm/5">
                    <UserRound className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                    <span className="min-w-0 flex-1 truncate font-medium">{participant.display_name}</span>
                    <span className="text-xs text-muted-foreground">{participant.speaker_label}</span>
                    {participant.identity_verified ? (
                        <Badge variant="outline" className="gap-1">
                            <BadgeCheck className="size-3" aria-hidden="true" /> Verified
                        </Badge>
                    ) : (
                        <Badge variant="outline">Unverified</Badge>
                    )}
                </li>
            ))}
        </ul>
    );
}
