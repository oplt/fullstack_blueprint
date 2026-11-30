/* eslint-disable react-hooks/set-state-in-effect */
import { lazy, Suspense, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useLocation, useNavigate } from "react-router-dom";
import { MessageSquareMore } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { StatusDot } from "@/components/ui/StatusDot";
import { cn } from "@/lib/utils";
import { useApplicationConfiguration } from "@/app/configuration";
import { ROUTES } from "@/app/routes";
import { capabilityAvailability, serverStateFromPlatformMetadata } from "@/lib/capabilities";
import { useAuth } from "@/features/identity/authContext";
import { usePlatformMetadata } from "@/features/platform/hooks";
import { useAssistantContext } from "./AiAssistantContext";

const AiChatWindow = lazy(() => import("./AiChatWindow").then((module) => ({ default: module.AiChatWindow })));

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
    const location = useLocation();
    const navigate = useNavigate();
    const { pageContext, includePageContext, setIncludePageContext, retrievalMode, setRetrievalMode } =
        useAssistantContext();
    const available = capabilityAvailability("ai", configuration, serverStateFromPlatformMetadata(metadata)).available;
    const onAiPage = location.pathname === ROUTES.ai;
    const [floatingMode, setFloatingMode] = useState<"closed" | "open">("closed");
    const [collapsedOverride, setCollapsedOverride] = useState(false);
    const [activated, setActivated] = useState(false);
    const [activity, setActivity] = useState({ generating: false, speechStatus: "idle" });

    useEffect(() => {
        if (onAiPage || floatingMode === "open") setActivated(true);
    }, [floatingMode, onAiPage]);

    useEffect(() => {
        if (!onAiPage) setCollapsedOverride(false);
    }, [onAiPage]);

    if (!isAuthenticated || !available) return null;
    const presentation = onAiPage
        ? collapsedOverride
            ? "collapsed"
            : "inline"
        : floatingMode === "open"
          ? "floating"
          : "collapsed";
    const expanded = presentation !== "collapsed";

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
                onClick={() => {
                    if (expanded) {
                        if (onAiPage) setCollapsedOverride(true);
                        else setFloatingMode("closed");
                    } else if (onAiPage) {
                        setCollapsedOverride(false);
                    } else {
                        setFloatingMode("open");
                    }
                }}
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
                    "overlay-surface flex rounded-xl [&[hidden]]:hidden",
                    presentation === "inline"
                        ? "relative inset-auto z-auto mb-4 h-auto w-full max-w-none shadow-none"
                        : "fixed right-[calc(1rem+env(safe-area-inset-right,0px))] bottom-[calc(4.75rem+env(safe-area-inset-bottom,0px))] left-auto z-(--z-overlay) h-[min(600px,calc(100dvh-7rem))] w-[min(420px,calc(100vw-var(--shell-sidebar-width,var(--sidebar-width))-2rem))] overflow-hidden max-sm:inset-[calc(var(--header-height)+env(safe-area-inset-top,0px)+0.5rem)_calc(0.5rem+env(safe-area-inset-right,0px))_calc(0.5rem+env(safe-area-inset-bottom,0px))_calc(0.5rem+env(safe-area-inset-left,0px))] max-sm:h-auto max-sm:w-auto max-sm:rounded-lg",
                )}
                data-presentation={presentation === "inline" ? "inline" : "floating"}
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
                            presentation={presentation === "inline" ? "inline" : "floating"}
                            speechEnabled={speechEnabled}
                            speechLimits={speechLimits}
                            pageContext={pageContext}
                            contextEnabled={includePageContext}
                            onToggleContext={() => setIncludePageContext(!includePageContext)}
                            retrievalMode={retrievalMode}
                            onRetrievalModeChange={setRetrievalMode}
                            onMinimize={onAiPage ? undefined : () => setFloatingMode("closed")}
                            onActivityChange={setActivity}
                            onExpand={
                                onAiPage
                                    ? undefined
                                    : () => {
                                          navigate(ROUTES.ai);
                                      }
                            }
                        />
                    </Suspense>
                )}
            </div>
        </>
    );
}
