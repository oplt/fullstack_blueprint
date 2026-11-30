/* eslint-disable react-refresh/only-export-components */
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { matchPath, useLocation } from "react-router-dom";
import { ROUTES } from "@/app/routes";
import { useAuth } from "@/features/identity/authContext";

export type AssistantModule =
    | "dashboard"
    | "projects"
    | "calendar"
    | "ai"
    | "rag"
    | "memory"
    | "agent"
    | "observability"
    | "profile"
    | "notifications"
    | "admin"
    | "other";

export type AssistantPageContext = Readonly<{
    module: AssistantModule;
    route?: string;
    projectId?: string;
    taskId?: string;
    documentIds?: readonly string[];
    recordingId?: string;
    transcriptId?: string;
    includePageContext: boolean;
    retrievalMode?: "auto" | "required" | "disabled";
}>;

type ResourceContext = Pick<
    AssistantPageContext,
    "projectId" | "taskId" | "documentIds" | "recordingId" | "transcriptId"
>;

export type AssistantMode = "collapsed" | "floating" | "docked" | "fullscreen";

export type AssistantIntentMode = "auto" | "chat" | "documents" | "notes" | "actions" | "meeting";

type AssistantContextValue = Readonly<{
    pageContext: AssistantPageContext;
    includePageContext: boolean;
    setIncludePageContext: (enabled: boolean) => void;
    registerResources: (resources: ResourceContext) => void;
    retrievalMode: "auto" | "required" | "disabled";
    setRetrievalMode: (mode: "auto" | "required" | "disabled") => void;
    intentMode: AssistantIntentMode;
    setIntentMode: (mode: AssistantIntentMode) => void;
    /** Single authoritative assistant presentation mode for the whole shell. */
    mode: AssistantMode;
    setMode: (mode: AssistantMode) => void;
    /** Conversation requested by another surface, such as AI Studio. */
    requestedChatId: string | null;
    openConversation: (chatId: string) => void;
    consumeRequestedChat: () => void;
}>;

const STORAGE_KEY = "blueprint.assistant.context-enabled";
const EMPTY_RESOURCES: ResourceContext = {};

const AiAssistantContext = createContext<AssistantContextValue | null>(null);

const MODULE_ROUTES: readonly (readonly [string, AssistantModule])[] = [
    [ROUTES.dashboard, "dashboard"],
    [ROUTES.project, "projects"],
    [ROUTES.projects, "projects"],
    [ROUTES.calendar, "calendar"],
    [ROUTES.aiKnowledge, "rag"],
    [ROUTES.aiMemory, "memory"],
    [ROUTES.aiAgents, "agent"],
    [ROUTES.ai, "ai"],
    [ROUTES.rag, "rag"],
    [ROUTES.memory, "memory"],
    [ROUTES.agent, "agent"],
    [ROUTES.observability, "observability"],
    [ROUTES.profile, "profile"],
    [ROUTES.notifications, "notifications"],
];

function moduleForPath(pathname: string): AssistantModule {
    return (
        MODULE_ROUTES.find(([path]) => matchPath({ path, end: false }, pathname))?.[1] ??
        (pathname.startsWith("/admin") ? "admin" : "other")
    );
}

function preferenceKey(userId?: string): string {
    return userId ? `${STORAGE_KEY}:${encodeURIComponent(userId)}` : STORAGE_KEY;
}

function readIncludeContext(userId?: string): boolean {
    try {
        return window.localStorage.getItem(preferenceKey(userId)) !== "false";
    } catch {
        return true;
    }
}

function writeIncludeContext(enabled: boolean, userId?: string) {
    try {
        window.localStorage.setItem(preferenceKey(userId), String(enabled));
    } catch {
        /* optional UI preference */
    }
}

export function AiAssistantProvider({ children }: { children: ReactNode }) {
    const location = useLocation();
    const { currentUser } = useAuth();
    const userId = currentUser?.id;
    const [includePageContext, setIncludeState] = useState(() => readIncludeContext(userId));
    const [retrievalMode, setRetrievalMode] = useState<"auto" | "required" | "disabled">("auto");
    const [intentMode, setIntentMode] = useState<AssistantIntentMode>("auto");
    const [mode, setMode] = useState<AssistantMode>("collapsed");
    const [requestedChatId, setRequestedChatId] = useState<string | null>(null);
    const [resourceState, setResourceState] = useState<{
        locationKey: string;
        resources: ResourceContext;
    }>({ locationKey: location.key, resources: EMPTY_RESOURCES });
    const projectId = location.pathname.match(/^\/projects\/([^/]+)/)?.[1];
    const resources = resourceState.locationKey === location.key ? resourceState.resources : EMPTY_RESOURCES;

    const setIncludePageContext = useCallback(
        (enabled: boolean) => {
            setIncludeState(enabled);
            writeIncludeContext(enabled, userId);
        },
        [userId],
    );

    const registerResources = useCallback(
        (next: ResourceContext) => {
            setResourceState({ locationKey: location.key, resources: { ...next } });
        },
        [location.key],
    );

    const openConversation = useCallback((chatId: string) => {
        setRequestedChatId(chatId);
        setMode("floating");
    }, []);

    const consumeRequestedChat = useCallback(() => setRequestedChatId(null), []);

    const pageContext = useMemo<AssistantPageContext>(
        () => ({
            module: moduleForPath(location.pathname),
            route: location.pathname,
            projectId: resources.projectId ?? projectId,
            taskId: resources.taskId,
            documentIds: resources.documentIds,
            recordingId: resources.recordingId,
            transcriptId: resources.transcriptId,
            includePageContext,
        }),
        [includePageContext, location.pathname, projectId, resources],
    );

    const value = useMemo(
        () => ({
            pageContext,
            includePageContext,
            setIncludePageContext,
            registerResources,
            retrievalMode,
            setRetrievalMode,
            intentMode,
            setIntentMode,
            mode,
            setMode,
            requestedChatId,
            openConversation,
            consumeRequestedChat,
        }),
        [
            consumeRequestedChat,
            includePageContext,
            intentMode,
            mode,
            openConversation,
            pageContext,
            registerResources,
            requestedChatId,
            retrievalMode,
            setIncludePageContext,
        ],
    );

    return <AiAssistantContext.Provider value={value}>{children}</AiAssistantContext.Provider>;
}

export function useAssistantContext(): AssistantContextValue {
    const value = useContext(AiAssistantContext);
    if (!value) throw new Error("AiAssistantProvider is required");
    return value;
}

/** Feature pages may register explicit, user-selected resource references. */
export function useAssistantResources(resources: ResourceContext) {
    const { registerResources } = useAssistantContext();
    const { projectId, taskId, recordingId, transcriptId } = resources;
    const documents = resources.documentIds?.join(",") ?? "";
    useEffect(() => {
        registerResources({
            projectId,
            taskId,
            recordingId,
            transcriptId,
            documentIds: documents ? documents.split(",") : undefined,
        });
        return () => registerResources({});
    }, [documents, projectId, registerResources, recordingId, taskId, transcriptId]);
}
