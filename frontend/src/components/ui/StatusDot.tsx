import type { ComponentProps } from "react";
import { cn } from "@/lib/utils";

const statusDotToneClass = {
    neutral: "bg-muted-foreground",
    info: "bg-information",
    success: "bg-success",
    warning: "bg-warning",
    danger: "bg-destructive",
    recording: "bg-destructive",
    generating: "bg-link",
} as const;

type StatusDotTone = keyof typeof statusDotToneClass;

type StatusDotProps = Omit<ComponentProps<"span">, "children"> & {
    tone?: StatusDotTone;
    /** Animate the dot for transient recording/generating states. */
    pulse?: boolean;
    /** Optional accessible label; when omitted the dot is decorative. */
    label?: string;
};

const pulsingTones = new Set<StatusDotTone>(["recording", "generating"]);

/**
 * One semantic status indicator for recording, generating and other states.
 * Callers position it explicitly with className when overlaying the launcher.
 */
export function StatusDot({
    tone = "neutral",
    pulse = pulsingTones.has(tone),
    label,
    className,
    ...props
}: StatusDotProps) {
    return (
        <span
            data-slot="status-dot"
            data-tone={tone}
            className={cn(
                "inline-block size-2 shrink-0 rounded-full",
                statusDotToneClass[tone],
                pulse && "animate-pulse motion-reduce:animate-none",
                className,
            )}
            role={label ? "img" : undefined}
            aria-label={label}
            aria-hidden={label ? undefined : true}
            {...props}
        />
    );
}

export type { StatusDotTone };
