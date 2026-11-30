/* eslint-disable react-hooks/set-state-in-effect */
import { lazy, Suspense, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { MessageSquareMore } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { StatusDot } from "@/components/ui/StatusDot";
import { cn } from "@/lib/utils";
import { useApplicationConfiguration } from "@/app/configuration";
import { capabilityAvailability, serverStateFromPlatformMetadata } from "@/lib/capabilities";
import { useAuth } from "@/features/identity/authContext";
import { usePlatformMetadata } from "@/features/platform/hooks";
import { useAssistantContext } from "./AiAssistantContext";

const AiChatWindow = lazy(() => import("./AiChatWindow").then((module) => ({ default: module.AiChatWindow })));

const floatingPanelClass =
    "fixed right-[calc(1rem+env(safe-area-inset-right,0px))] bottom-[calc(4.75rem+env(safe-area-inset-bottom,0px))] left-auto z-(--z-overlay) h-[min(600px,calc(100dvh-7rem))] w-[min(420px,calc(100vw-var(--shell-sidebar-width,var(--sidebar-width))-2rem))] overflow-hidden rounded-xl max-sm:inset-[calc(var(--header-height)+env(safe-area-inset-top,0px)+0.5rem)_calc(0.5rem+env(safe-area-inset-right,0px))_calc(0.5rem+env(safe-area-inset-bottom,0px))_calc(0.5rem+env(safe-area-inset-left,0px))] max-sm:h-auto max-sm:w-auto max-sm:rounded-lg";
const dockedPanelClass =
    "fixed top-(--header-height) right-0 bottom-0 z-(--z-overlay) h-auto w-[min(420px,100vw)] overflow-hidden rounded-none border-y-0 border-r-0 max-sm:top-0 max-sm:right-0 max-sm:bottom-0 max-sm:left-0 max-sm:w-auto";
const fullscreenPanelClass =
    "fixed inset-x-0 top-(--header-height) bottom-0 z-(--z-overlay) h-auto w-auto overflow-hidden rounded-none border-0 max-sm:top-0";

/**
 * One persistent assistant instance for the whole authenticated shell.
 * Presentation changes never remount the chat, composer or speech lifecycle.
 */
// eslint-disable-next-line complexity
export function AiAssistantHost() {
    const { t } = useTranslation();
    const { isAuthenticated } = useAuth();
    const configuration = useApplicationConfiguration();
    const { data: metadata } = usePlatformMetadata();
    const {
        pageContext,
        includePageContext,
        setIncludePageContext,
        retrievalMode,
        setRetrievalMode,
        intentMode,
        setIntentMode,
        mode,
        setMode,
        requestedChatId,
        consumeRequestedChat,
    } = useAssistantContext();
    const available = capabilityAvailability("ai", configuration, serverStateFromPlatformMetadata(metadata)).available;
    const [activated, setActivated] = useState(false);
    const [activity, setActivity] = useState({ generating: false, speechStatus: "idle" });

    useEffect(() => {
        if (mode !== "collapsed") setActivated(true);
    }, [mode]);

    if (!isAuthenticated || !available) return null;
    const expanded = mode !== "collapsed";
    const presentation = mode === "collapsed" ? "floating" : mode;

    const speechEnabled = metadata?.speech?.enabled ?? metadata?.available_features?.includes("speech") === true;
    const speechLimits = metadata?.speech
        ? {
              maxAudioMs: Math.round(metadata.speech.max_duration_seconds * 1000),
              maxAudioBytes: metadata.speech.max_audio_bytes,
          }
        : undefined;
    const recordingActive = activity.speechStatus === "recording" || activity.speechStatus === "paused";
    const showPanel = activated && expanded;

    return (
        <>
            <Button
                type="button"
                className="fixed right-[calc(1rem+env(safe-area-inset-right,0px))] bottom-[calc(1rem+env(safe-area-inset-bottom,0px))] left-auto z-(--z-overlay) size-13 shadow-overlay isolate max-sm:right-[calc(0.75rem+env(safe-area-inset-right,0px))]"
                size="icon"
                aria-label={
                    recordingActive
                        ? t("ai.assistant.toggleRecording", {
                              defaultValue: "Recording — toggle AI Assistant",
                          })
                        : expanded
                          ? t("ai.assistant.minimize", {
                                defaultValue: "Minimize AI Assistant",
                            })
                          : activity.generating
                            ? t("ai.assistant.openGenerating", {
                                  defaultValue: "AI is preparing an answer — open assistant",
                              })
                            : t("ai.assistant.open", {
                                  defaultValue: "Open AI Assistant",
                              })
                }
                aria-expanded={expanded}
                data-recording={recordingActive}
                data-generating={activity.generating}
                data-expanded={expanded}
                onClick={() => setMode(expanded ? "collapsed" : "floating")}
            >
                <MessageSquareMore aria-hidden="true" />
                {(recordingActive || activity.generating) && (
                    <StatusDot
                        tone={recordingActive ? "recording" : "generating"}
                        className="absolute -top-0.5 -right-0.5 ring-2 ring-background"
                    />
                )}
            </Button>
            <div
                className={cn(
                    "overlay-surface flex [&[hidden]]:hidden",
                    mode === "docked"
                        ? dockedPanelClass
                        : mode === "fullscreen"
                          ? fullscreenPanelClass
                          : floatingPanelClass,
                )}
                data-presentation={presentation}
                hidden={!showPanel}
                aria-label={t("ai.assistant.panel", { defaultValue: "AI Assistant panel" })}
            >
                {activated && (
                    <Suspense
                        fallback={
                            <div className="flex flex-col gap-3 p-3" role="status">
                                <Skeleton className="h-8 w-2/3" />
                                <Skeleton className="h-40 w-full" />
                                <Skeleton className="h-12 w-full" />
                            </div>
                        }
                    >
                        <AiChatWindow
                            presentation={presentation}
                            speechEnabled={speechEnabled}
                            speechLimits={speechLimits}
                            pageContext={pageContext}
                            contextEnabled={includePageContext}
                            onToggleContext={() => setIncludePageContext(!includePageContext)}
                            retrievalMode={retrievalMode}
                            onRetrievalModeChange={setRetrievalMode}
                            intentMode={intentMode}
                            onIntentModeChange={setIntentMode}
                            onMinimize={() => setMode("collapsed")}
                            onModeChange={setMode}
                            onActivityChange={setActivity}
                            resumeChatId={requestedChatId}
                            onResumeHandled={consumeRequestedChat}
                        />
                    </Suspense>
                )}
            </div>
        </>
    );
}
