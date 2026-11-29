import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Bot, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ChatComposer } from "./ChatComposer.tsx";
import { ConversationHistory } from "./components";
import { streamChat } from "./streamChat.ts";
import type { SpeechLimits } from "@/shared/speech/types";
import type { AiMessage } from "./types";

const MAX_MESSAGES = 200;
const BOTTOM_THRESHOLD_PX = 80;

type PendingUpdate = { controller: AbortController; id: string; content: string };

export function AiChatWindow({
    speechEnabled = false,
    speechLimits,
}: {
    speechEnabled?: boolean;
    speechLimits?: SpeechLimits;
}) {
    const { t } = useTranslation();
    const [draft, setDraft] = useState("");
    const [messages, setMessages] = useState<AiMessage[]>([]);
    const [generating, setGenerating] = useState(false);
    const [error, setError] = useState("");
    const [chatSession, setChatSession] = useState(0);
    const request = useRef<AbortController | null>(null);
    const history = useRef<HTMLDivElement>(null);
    const stickToBottom = useRef(true);
    const frame = useRef<number | null>(null);
    const pending = useRef<PendingUpdate | null>(null);

    const clearPending = useCallback((controller?: AbortController) => {
        if (controller && pending.current && pending.current.controller !== controller) return;
        if (frame.current !== null) cancelAnimationFrame(frame.current);
        frame.current = null;
        pending.current = null;
    }, []);

    useEffect(
        () => () => {
            request.current?.abort();
            request.current = null;
            clearPending();
        },
        [clearPending],
    );

    useEffect(() => {
        const element = history.current;
        if (element && stickToBottom.current) element.scrollTop = element.scrollHeight;
    }, [messages]);

    function scheduleStreamingUpdate(controller: AbortController, id: string, content: string) {
        pending.current = { controller, id, content };
        if (frame.current !== null) return;
        frame.current = requestAnimationFrame(() => {
            frame.current = null;
            const next = pending.current;
            pending.current = null;
            if (!next || request.current !== next.controller) return;
            setMessages((items) =>
                items.map((item) => (item.id === next.id ? { ...item, content: next.content, streaming: true } : item)),
            );
        });
    }

    function flushStreamingUpdate(controller: AbortController, id: string, content: string, streaming: boolean) {
        clearPending(controller);
        if (request.current !== controller) return;
        setMessages((items) => items.map((item) => (item.id === id ? { ...item, content, streaming } : item)));
    }

    function newChat() {
        request.current?.abort();
        request.current = null;
        clearPending();
        setGenerating(false);
        setMessages([]);
        setDraft("");
        setError("");
        stickToBottom.current = true;
        setChatSession((previous) => previous + 1);
    }

    async function send(text: string) {
        if (request.current || !text.trim()) return;
        const controller = new AbortController();
        request.current = controller;
        const userId = crypto.randomUUID();
        const assistantId = crypto.randomUUID();
        setDraft("");
        setError("");
        setGenerating(true);
        stickToBottom.current = true;
        setMessages((items) => {
            const next: AiMessage[] = [
                ...items,
                { id: userId, role: "user", content: text, citations: [] },
                { id: assistantId, role: "assistant", content: "", citations: [], streaming: true },
            ];
            return next.length > MAX_MESSAGES ? next.slice(-MAX_MESSAGES) : next;
        });
        try {
            const final = await streamChat(
                text,
                (content) => {
                    if (request.current === controller) {
                        scheduleStreamingUpdate(controller, assistantId, content);
                    }
                },
                controller.signal,
            );
            if (request.current === controller) {
                flushStreamingUpdate(controller, assistantId, final, false);
            }
        } catch {
            if (request.current === controller && !controller.signal.aborted) {
                clearPending(controller);
                setError(
                    t("ai.chat.responseFailed", {
                        defaultValue: "The AI response could not be completed. Try sending your message again.",
                    }),
                );
                setDraft(text);
            }
        } finally {
            if (request.current === controller) {
                clearPending(controller);
                request.current = null;
                setMessages((items) =>
                    items.map((item) =>
                        item.id === assistantId
                            ? {
                                  ...item,
                                  streaming: false,
                                  content:
                                      item.content ||
                                      (controller.signal.aborted
                                          ? t("ai.chat.responseStopped", { defaultValue: "Response stopped." })
                                          : t("ai.chat.noResponse", { defaultValue: "No response received." })),
                              }
                            : item,
                    ),
                );
                setGenerating(false);
            }
        }
    }

    return (
        <section id="ai-chat" className="ui-ai-chat" aria-label={t("ai.chat.title", { defaultValue: "AI Assistant" })}>
            <header className="ui-ai-chat-header">
                <div className="flex items-center gap-ui-sm">
                    <Bot aria-hidden="true" />
                    <h2 className="text-body-lg font-semibold">
                        {t("ai.chat.title", { defaultValue: "AI Assistant" })}
                    </h2>
                </div>
                <Button type="button" variant="ghost" size="sm" onClick={newChat}>
                    <Plus /> {t("ai.chat.newChat", { defaultValue: "New chat" })}
                </Button>
            </header>
            {messages.length === 0 ? (
                <p className="ui-ai-chat-greeting">
                    {t("ai.chat.greeting", { defaultValue: "How can I help you today?" })}
                </p>
            ) : (
                <div
                    ref={history}
                    className="ui-ai-chat-history"
                    onScroll={(event) => {
                        const element = event.currentTarget;
                        stickToBottom.current =
                            element.scrollHeight - element.scrollTop - element.clientHeight < BOTTOM_THRESHOLD_PX;
                    }}
                >
                    <ConversationHistory messages={messages} />
                </div>
            )}
            {error && (
                <p role="alert" className="text-body-sm text-destructive-deep">
                    {error}
                </p>
            )}
            <ChatComposer
                key={chatSession}
                value={draft}
                onChange={setDraft}
                onSend={(text) => {
                    void send(text);
                }}
                onStop={() => request.current?.abort()}
                generating={generating}
                speechEnabled={speechEnabled}
                speechLimits={speechLimits}
            />
            <p className="ui-ai-chat-footer">
                {t("ai.chat.independentRequest", {
                    defaultValue: "Each message is an independent AI request. Conversation context is not sent.",
                })}
            </p>
        </section>
    );
}
