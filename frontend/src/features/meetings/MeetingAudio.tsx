import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { apiFetch } from "@/lib/api";
import { queryKeys } from "@/lib/queryKeys";
import type { RecordingAudioResponse } from "@/lib/generated/types";

export function MeetingAudio({ recordingId }: { recordingId: string }) {
    const [enabled, setEnabled] = useState(false);
    const [params] = useSearchParams();
    const audio = useRef<HTMLAudioElement>(null);
    const at = Number(params.get("at") ?? 0);
    const source = useQuery({
        queryKey: queryKeys.meetings.audio(recordingId),
        enabled,
        retry: false,
        queryFn: ({ signal }) =>
            apiFetch<RecordingAudioResponse>(`/speech/recordings/${encodeURIComponent(recordingId)}/audio`, { signal }),
        staleTime: 30_000,
    });
    let url: string | undefined;
    try {
        if (source.data?.url) {
            const parsed = new URL(source.data.url, window.location.origin);
            if (["https:", "http:"].includes(parsed.protocol)) url = parsed.href;
        }
    } catch {
        /* Invalid media URLs are never assigned to the player. */
    }
    function seek() {
        const player = audio.current;
        if (player && Number.isFinite(at) && at >= 0 && Number.isFinite(player.duration))
            player.currentTime = Math.min(at / 1000, player.duration);
    }
    useEffect(() => {
        const player = audio.current;
        if (player && Number.isFinite(at) && at >= 0 && Number.isFinite(player.duration))
            player.currentTime = Math.min(at / 1000, player.duration);
    }, [at, url]);
    return (
        <div className="flex flex-col gap-2">
            {!enabled && (
                <Button variant="outline" type="button" onClick={() => setEnabled(true)}>
                    Load recording playback
                </Button>
            )}
            {source.isFetching && <p role="status">Loading recording…</p>}
            {source.isError && <p role="alert">Recording audio is unavailable. It may not have been retained.</p>}
            {url && (
                <audio
                    ref={audio}
                    controls
                    preload="metadata"
                    src={url}
                    onLoadedMetadata={seek}
                    aria-label="Meeting recording"
                    className="w-full"
                />
            )}
        </div>
    );
}
