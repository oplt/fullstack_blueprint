import { ArrowUpRight, MessageSquarePlus, Plus, Trash2 } from "lucide-react";
import {
    AlertDialog,
    AlertDialogClose,
    AlertDialogContent,
    AlertDialogDescription,
    AlertDialogTitle,
    AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/Feedback";
import { PageHeader, PageShell } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { notify } from "@/lib/notify";
import { useAssistantContext } from "@/features/ai/workspace/AiAssistantContext";
import { MAX_CHATS, useAiConversations } from "@/features/ai/workspace/conversationStore";

export default function AiConversationsPage() {
    const { chats, activeChat, newChat, deleteChat, clearLocalChats } = useAiConversations();
    const { openConversation, setMode } = useAssistantContext();

    function startConversation() {
        const id = newChat();
        if (!id) {
            notify({ message: "Local chat limit reached. Delete an old conversation first.", severity: "warning" });
            return;
        }
        openConversation(id);
    }

    return (
        <PageShell width="wide">
            <PageHeader
                title="Conversations"
                description="Resume a browser-saved conversation in the global assistant, or start a new one."
                primaryAction={
                    <Button type="button" onClick={startConversation} disabled={chats.length >= MAX_CHATS}>
                        <Plus />
                        New conversation
                    </Button>
                }
            />
            <SectionCard
                title="Local conversations"
                description="Conversations live in this browser. Opening one focuses the single global assistant."
                action={
                    <div className="flex flex-wrap gap-2">
                        <Button type="button" variant="outline" size="sm" onClick={() => setMode("floating")}>
                            <ArrowUpRight />
                            Open assistant
                        </Button>
                        <AlertDialog>
                            <AlertDialogTrigger
                                render={
                                    <Button type="button" variant="destructive" size="sm" disabled={!chats.length} />
                                }
                            >
                                <Trash2 />
                                Clear all
                            </AlertDialogTrigger>
                            <AlertDialogContent>
                                <div className="flex flex-col gap-2">
                                    <AlertDialogTitle>Clear all local conversations?</AlertDialogTitle>
                                    <AlertDialogDescription>
                                        This removes browser-saved chats and drafts. Server runs are not deleted.
                                    </AlertDialogDescription>
                                </div>
                                <div className="flex justify-end gap-2">
                                    <AlertDialogClose render={<Button variant="outline" type="button" />}>
                                        Cancel
                                    </AlertDialogClose>
                                    <AlertDialogClose
                                        render={
                                            <Button
                                                variant="destructive"
                                                type="button"
                                                onClick={() => clearLocalChats()}
                                            />
                                        }
                                    >
                                        Clear conversations
                                    </AlertDialogClose>
                                </div>
                            </AlertDialogContent>
                        </AlertDialog>
                    </div>
                }
            >
                {chats.length === 0 ? (
                    <EmptyState
                        icon={<MessageSquarePlus />}
                        title="No conversations yet"
                        description="Start a conversation and it will appear here for quick resumption."
                        action={
                            <Button type="button" onClick={startConversation}>
                                <Plus />
                                New conversation
                            </Button>
                        }
                    />
                ) : (
                    <ul className="flex flex-col gap-2">
                        {chats.map((conversation) => (
                            <li
                                key={conversation.id}
                                className="flex flex-col gap-2 rounded-lg border border-border p-3 sm:flex-row sm:items-center sm:justify-between"
                            >
                                <div className="min-w-0">
                                    <div className="flex flex-wrap items-center gap-2">
                                        <p className="min-w-0 truncate text-sm/5 font-medium">{conversation.title}</p>
                                        {conversation.id === activeChat.id && <Badge variant="secondary">Active</Badge>}
                                    </div>
                                    <p className="text-xs/4 text-muted-foreground">
                                        {conversation.messageCount} message
                                        {conversation.messageCount === 1 ? "" : "s"}
                                    </p>
                                </div>
                                <div className="flex shrink-0 flex-wrap gap-2">
                                    <Button type="button" size="sm" onClick={() => openConversation(conversation.id)}>
                                        <ArrowUpRight />
                                        Resume in assistant
                                    </Button>
                                    <AlertDialog>
                                        <AlertDialogTrigger
                                            render={
                                                <Button
                                                    type="button"
                                                    variant="ghost"
                                                    size="sm"
                                                    aria-label={`Delete ${conversation.title}`}
                                                />
                                            }
                                        >
                                            <Trash2 />
                                        </AlertDialogTrigger>
                                        <AlertDialogContent>
                                            <div className="flex flex-col gap-2">
                                                <AlertDialogTitle>Delete this conversation?</AlertDialogTitle>
                                                <AlertDialogDescription>
                                                    This removes the browser-saved conversation and its draft.
                                                </AlertDialogDescription>
                                            </div>
                                            <div className="flex justify-end gap-2">
                                                <AlertDialogClose render={<Button variant="outline" type="button" />}>
                                                    Cancel
                                                </AlertDialogClose>
                                                <AlertDialogClose
                                                    render={
                                                        <Button
                                                            variant="destructive"
                                                            type="button"
                                                            onClick={() => deleteChat(conversation.id)}
                                                        />
                                                    }
                                                >
                                                    Delete conversation
                                                </AlertDialogClose>
                                            </div>
                                        </AlertDialogContent>
                                    </AlertDialog>
                                </div>
                            </li>
                        ))}
                    </ul>
                )}
            </SectionCard>
        </PageShell>
    );
}
