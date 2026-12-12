import { SectionCard } from "@/components/Section";

import type { MeetingFull } from "./types";

export function MeetingSummary({ meeting }: { meeting: MeetingFull }) {
    const decisions = meeting.decisions?.length ?? 0;
    const actions = meeting.actions?.length ?? 0;
    const participants = meeting.participants?.length ?? 0;
    return (
        <SectionCard
            title="Meeting summary"
            description={`${participants} participants · ${decisions} decisions · ${actions} action proposals`}
        >
            {meeting.summary ? (
                <p className="whitespace-pre-wrap text-sm/6">{meeting.summary}</p>
            ) : (
                <p className="text-sm/5 text-muted-foreground">
                    No validated summary is available yet. Analysis may be queued or degraded.
                </p>
            )}
            {(
                [
                    ["Key topics", meeting.topics],
                    ["Risks and blockers", meeting.risks],
                    ["Open questions", meeting.open_questions],
                ] as const
            ).map(([title, items]) =>
                items?.length ? (
                    <section key={title} className="mt-3">
                        <h3 className="text-sm font-semibold">{title}</h3>
                        <ul className="mt-1 list-disc ps-5 text-sm/6">
                            {items.map((item, index) => (
                                <li key={`${title}-${index}`}>{item}</li>
                            ))}
                        </ul>
                    </section>
                ) : null,
            )}
        </SectionCard>
    );
}
