import type { Ref } from "react";

export function AudioWaveform({ waveformRef }: { waveformRef: Ref<HTMLDivElement> }) {
    return <div ref={waveformRef} className="w-full text-primary" aria-hidden="true" />;
}
