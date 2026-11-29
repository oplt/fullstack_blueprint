import { useEffect, useRef } from "react";
import { useMutation } from "@tanstack/react-query";
import { transcribeAudio } from "./api";

export function useTranscription() {
    const controller = useRef<AbortController | null>(null);
    const mutation = useMutation({
        mutationFn: ({ audio, signal }: { audio: Blob; signal: AbortSignal }) => transcribeAudio(audio, signal),
        retry: false,
        gcTime: 0,
    });
    const { reset } = mutation;
    useEffect(
        () => () => {
            controller.current?.abort();
            reset();
        },
        [reset],
    );

    function cancel() {
        controller.current?.abort();
        controller.current = null;
    }

    async function transcribe(audio: Blob) {
        controller.current?.abort();
        const request = new AbortController();
        controller.current = request;
        try {
            const result = await mutation.mutateAsync({ audio, signal: request.signal });
            request.signal.throwIfAborted();
            return result;
        } finally {
            if (controller.current === request) {
                controller.current = null;
                reset();
            }
        }
    }
    return { transcribe, cancel, isPending: mutation.isPending };
}
