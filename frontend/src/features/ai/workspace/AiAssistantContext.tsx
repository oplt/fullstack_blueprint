/* eslint-disable react-refresh/only-export-components */
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { matchPath, useLocation } from "react-router-dom";
import { ROUTES } from "@/app/routes";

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

type AssistantContextValue = Readonly<{
    pageContext: AssistantPageContext;
    includePageContext: boolean;
    setIncludePageContext: (enabled: boolean) => void;
    registerResources: (resources: ResourceContext) => void;
}>;

const STORAGE_KEY = "blueprint.assistant.context-enabled";
const EMPTY_RESOURCES: ResourceContext = {};

const AiAssistantContext = createContext<AssistantContextValue | null>(null);

const MODULE_ROUTES: readonly (readonly [string, AssistantModule])[] = [
    [ROUTES.dashboard, "dashboard"],
    [ROUTES.project, "projects"],
    [ROUTES.projects, "projects"],
    [ROUTES.calendar, "calendar"],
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

function readIncludeContext(): boolean {
    try {
        return window.localStorage.getItem(STORAGE_KEY) !== "false";
    } catch {
        return true;
    }
}

function writeIncludeContext(enabled: boolean) {
    try {
        window.localStorage.setItem(STORAGE_KEY, String(enabled));
    } catch {
        /* optional UI preference */
    }
}

export function AiAssistantProvider({ children }: { children: ReactNode }) {
    const location = useLocation();
    const [includePageContext, setIncludeState] = useState(readIncludeContext);
    const [resourceState, setResourceState] = useState<{
        path: string;
        resources: ResourceContext;
    }>({ path: location.pathname, resources: EMPTY_RESOURCES });
    const projectId = location.pathname.match(/^\/projects\/([^/]+)/)?.[1];
    const resources = resourceState.path === location.pathname ? resourceState.resources : EMPTY_RESOURCES;

    const setIncludePageContext = useCallback((enabled: boolean) => {
        setIncludeState(enabled);
        writeIncludeContext(enabled);
    }, []);

    const registerResources = useCallback(
        (next: ResourceContext) => {
            setResourceState({ path: location.pathname, resources: { ...next } });
        },
        [location.pathname],
    );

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
        () => ({ pageContext, includePageContext, setIncludePageContext, registerResources }),
        [includePageContext, pageContext, registerResources, setIncludePageContext],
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
    }, [documents, projectId, registerResources, recordingId, taskId, transcriptId]);
}
