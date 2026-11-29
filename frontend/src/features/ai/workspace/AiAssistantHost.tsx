/* eslint-disable react-hooks/set-state-in-effect */
import { lazy, Suspense, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useLocation, useNavigate } from "react-router-dom";
import { Bot } from "lucide-react";
import { Button } from "@/components/ui/button";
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
    const { pageContext, includePageContext, setIncludePageContext } = useAssistantContext();
    const available = capabilityAvailability("ai", configuration, serverStateFromPlatformMetadata(metadata)).available;
    const onAiPage = location.pathname === ROUTES.ai;
    const [openedState, setOpened] = useState(false);
    const [minimized, setMinimized] = useState(false);
    const [mounted, setMounted] = useState(false);
    const [activity, setActivity] = useState({ generating: false, recording: false });

    useEffect(() => {
        if (onAiPage) {
            setOpened(true);
            setMinimized(false);
        }
    }, [onAiPage]);

    useEffect(() => {
        if (openedState || onAiPage) setMounted(true);
    }, [onAiPage, openedState]);

    if (!isAuthenticated || !available) return null;

    const speechEnabled = metadata?.speech?.enabled ?? metadata?.available_features?.includes("speech") === true;
    const speechLimits = metadata?.speech
        ? {
              maxAudioMs: Math.round(metadata.speech.max_duration_seconds * 1000),
              maxAudioBytes: metadata.speech.max_audio_bytes,
          }
        : undefined;
    const showLauncher = minimized || (!onAiPage && !openedState);
    const showPanel = mounted && !minimized;

    return (
        <>
            {showLauncher && (
                <Button
                    type="button"
                    className="ui-ai-assistant-launcher"
                    size="icon"
                    aria-label={
                        activity.recording
                            ? t("ai.assistant.openRecording", {
                                  defaultValue: "Recording — open AI Assistant",
                              })
                            : t("ai.assistant.open", { defaultValue: "Open AI Assistant" })
                    }
                    data-recording={activity.recording}
                    onClick={() => {
                        setOpened(true);
                        setMinimized(false);
                    }}
                >
                    <Bot aria-hidden="true" />
                    {activity.recording && <span className="ui-ai-assistant-recording-dot" aria-hidden="true" />}
                </Button>
            )}
            <div
                className="ui-ai-assistant-panel"
                data-presentation={onAiPage ? "inline" : "floating"}
                hidden={!showPanel}
                aria-label={t("ai.assistant.panel", { defaultValue: "AI Assistant panel" })}
            >
                {mounted && (
                    <Suspense fallback={null}>
                        <AiChatWindow
                            speechEnabled={speechEnabled}
                            speechLimits={speechLimits}
                            pageContext={pageContext}
                            contextEnabled={includePageContext}
                            onToggleContext={() => setIncludePageContext(!includePageContext)}
                            onMinimize={() => setMinimized(true)}
                            onActivityChange={setActivity}
                            onExpand={() => {
                                navigate(ROUTES.ai);
                                setOpened(true);
                                setMinimized(false);
                            }}
                        />
                    </Suspense>
                )}
            </div>
        </>
    );
}
