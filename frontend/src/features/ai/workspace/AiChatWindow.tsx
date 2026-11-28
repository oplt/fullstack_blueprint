import { useEffect, useRef, useState } from "react";
import { Bot } from "lucide-react";
import { ChatComposer } from "./ChatComposer.tsx";
import { ConversationHistory } from "./components";
import { streamChat } from "./streamChat.ts";
import type { AiMessage } from "./types";

export function AiChatWindow({ speechEnabled = false }: { speechEnabled?: boolean }) {
    const [draft, setDraft] = useState("");
    const [messages, setMessages] = useState<AiMessage[]>([]);
    const [generating, setGenerating] = useState(false);
    const [error, setError] = useState("");
    const request = useRef<AbortController | null>(null);
    const history = useRef<HTMLDivElement>(null);
    useEffect(() => () => { request.current?.abort(); request.current = null; }, []);
    useEffect(() => { if (history.current) history.current.scrollTop = history.current.scrollHeight; }, [messages]);

    async function send(text: string) {
        if (request.current || !text.trim()) return;
        const controller = new AbortController();
        request.current = controller;
        const userId = crypto.randomUUID();
        const replyId = crypto.randomUUID();
        setDraft("");
        setError("");
        setGenerating(true);
        setMessages((items) => [...items, { id: userId, role: "user", content: text, citations: [] }, { id: replyId, role: "assistant", content: "", citations: [], streaming: true }]);
        const update = (content: string, streaming: boolean) => setMessages((items) => items.map((item) => item.id === replyId ? { ...item, content, streaming } : item));
        try {
            const final = await streamChat(text, (content) => {
                if (request.current === controller) update(content, true);
            }, controller.signal);
            if (request.current === controller) update(final, false);
        } catch {
            if (request.current === controller && !controller.signal.aborted) {
                setError("The AI response could not be completed. Try sending your message again.");
                setDraft(text);
            }
        } finally {
            if (request.current === controller) {
                request.current = null;
                setMessages((items) => items.map((item) => item.id === replyId ? { ...item, streaming: false, content: item.content || (controller.signal.aborted ? "Response stopped." : "No response received.") } : item));
                setGenerating(false);
            }
        }
    }

    return (
        <section id="ai-chat" className="ui-ai-chat" aria-label="AI Assistant">
            <header className="flex items-center gap-ui-sm">
                <Bot aria-hidden="true" />
                <h2 className="text-body-lg font-semibold">AI Assistant</h2>
            </header>
            {messages.length === 0 ? <p className="ui-ai-chat-greeting">How can I help you today?</p> : (
                <div ref={history} className="ui-ai-chat-history"><ConversationHistory messages={messages} /></div>
            )}
            {error && <p role="alert" className="text-body-sm text-destructive-deep">{error}</p>}
            <ChatComposer value={draft} onChange={setDraft} onSend={(text) => { void send(text); }} onStop={() => request.current?.abort()} generating={generating} speechEnabled={speechEnabled} />
            <p className="text-body-sm text-muted-foreground">Each message is an independent AI request. Conversation context is not sent.</p>
        </section>
    );
}
