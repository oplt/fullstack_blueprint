export type SpeechStatus =
    "idle" | "requesting" | "recording" | "paused" | "stopping" | "recorded" | "transcribing" | "error";

export type SpeechLimits = {
    maxAudioMs?: number;
    maxSessionMs?: number;
    maxAudioBytes?: number;
};
