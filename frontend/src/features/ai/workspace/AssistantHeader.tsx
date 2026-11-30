import { useTranslation } from "react-i18next";
import { Bot, Globe2, History, Maximize2, Minimize, Minimize2, PanelRight, PanelRightClose, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { AssistantPageContext } from "./AiAssistantContext";
type AiChatPresentation = "page" | "floating" | "docked" | "fullscreen";

type Props = {
    presentation: AiChatPresentation;
    pageContext?: AssistantPageContext;
    contextEnabled: boolean;
    onToggleContext?: () => void;
    showHistory: boolean;
    onToggleHistory: () => void;
    onNewChat: () => void;
    onMinimize?: () => void;
    onModeChange?: (mode: Exclude<AiChatPresentation, "page">) => void;
    externalSelected: boolean;
    busy: boolean;
};

export function AssistantHeader({
    presentation,
    pageContext,
    contextEnabled,
    onToggleContext,
    showHistory,
    onToggleHistory,
    onNewChat,
    onMinimize,
    onModeChange,
    externalSelected,
    busy,
}: Props) {
    const { t } = useTranslation();
    const docked = presentation === "docked";
    const fullscreen = presentation === "fullscreen";
    const contextLabel = pageContext
        ? t(`ai.assistant.modules.${pageContext.module}`, { defaultValue: pageContext.module })
        : t("ai.assistant.noContext", { defaultValue: "No page context" });
    return (
        <header className="shrink-0 space-y-2 border-b border-border pb-2">
            <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
                <div className="flex min-w-0 items-center gap-2">
                    <span className="flex size-8 shrink-0 items-center justify-center rounded-md bg-muted">
                        <Bot className="size-4" aria-hidden="true" />
                    </span>
                    <div className="min-w-0">
                        <h2 className="truncate text-sm/5 font-semibold">
                            {t("ai.chat.title", { defaultValue: "AI Assistant" })}
                        </h2>
                        <p className="truncate text-xs/4 text-muted-foreground">
                            {t("ai.assistant.subtitle", { defaultValue: "Workspace assistant" })}
                        </p>
                    </div>
                </div>
                <div
                    className="flex flex-wrap items-center gap-1"
                    role="group"
                    aria-label={t("ai.assistant.controls", { defaultValue: "Assistant controls" })}
                >
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon-sm"
                        aria-label={t("ai.chat.history", { defaultValue: "History" })}
                        title={t("ai.chat.history", { defaultValue: "History" })}
                        aria-expanded={showHistory}
                        onClick={onToggleHistory}
                    >
                        <History aria-hidden="true" />
                    </Button>
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon-sm"
                        disabled={busy}
                        aria-label={t("ai.chat.newChat", { defaultValue: "New chat" })}
                        title={t("ai.chat.newChat", { defaultValue: "New chat" })}
                        onClick={onNewChat}
                    >
                        <Plus aria-hidden="true" />
                    </Button>
                    {onModeChange && presentation !== "page" && (
                        <>
                            <Button
                                type="button"
                                variant="ghost"
                                size="icon-sm"
                                aria-label={t(docked || fullscreen ? "ai.assistant.undock" : "ai.assistant.dock", {
                                    defaultValue: docked || fullscreen ? "Undock assistant" : "Dock assistant",
                                })}
                                onClick={() => onModeChange(presentation === "floating" ? "docked" : "floating")}
                            >
                                {docked || fullscreen ? (
                                    <PanelRightClose aria-hidden="true" />
                                ) : (
                                    <PanelRight aria-hidden="true" />
                                )}
                            </Button>
                            <Button
                                type="button"
                                variant="ghost"
                                size="icon-sm"
                                aria-label={t(fullscreen ? "ai.assistant.exitFullscreen" : "ai.assistant.fullscreen", {
                                    defaultValue: fullscreen ? "Exit fullscreen" : "Open fullscreen",
                                })}
                                onClick={() => onModeChange(fullscreen ? "floating" : "fullscreen")}
                            >
                                {fullscreen ? <Minimize aria-hidden="true" /> : <Maximize2 aria-hidden="true" />}
                            </Button>
                        </>
                    )}
                    {onMinimize && (
                        <Button
                            type="button"
                            variant="ghost"
                            size="icon-sm"
                            aria-label={t("ai.assistant.minimize", { defaultValue: "Minimize assistant" })}
                            onClick={onMinimize}
                        >
                            <Minimize2 aria-hidden="true" />
                        </Button>
                    )}
                </div>
            </div>
            {onToggleContext && (
                <div className="flex min-w-0 items-center justify-between gap-2">
                    <div className="flex min-w-0 items-center gap-2 text-xs/4 text-muted-foreground">
                        <Globe2 className="size-4 shrink-0" aria-hidden="true" />
                        <span className="truncate">
                            {externalSelected
                                ? t("ai.assistant.externalContextOff", {
                                      defaultValue: "External source selected; page context policy applies",
                                  })
                                : contextEnabled
                                  ? t("ai.assistant.currentContext", {
                                        defaultValue: "Context: {{context}}",
                                        context: contextLabel,
                                    })
                                  : t("ai.chat.contextOff", { defaultValue: "Context off" })}
                        </span>
                    </div>
                    <Button
                        type="button"
                        size="sm"
                        variant={contextEnabled ? "secondary" : "outline"}
                        aria-label={t("ai.chat.contextTitle", { defaultValue: "Include current page context" })}
                        aria-pressed={contextEnabled}
                        disabled={busy}
                        onClick={onToggleContext}
                    >
                        {contextEnabled
                            ? t("ai.assistant.on", { defaultValue: "On" })
                            : t("ai.assistant.off", { defaultValue: "Off" })}
                    </Button>
                </div>
            )}
        </header>
    );
}
