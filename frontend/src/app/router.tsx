import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { lazy, Suspense, type ComponentType, type LazyExoticComponent } from "react";
import { BrowserRouter, Link, Navigate, Route, Routes } from "react-router-dom";
import { ProtectedRoute } from "./ProtectedRoute";
import { useAuth } from "../features/identity/useAuth";
import { usePlatformMetadata } from "../features/platform/hooks";
import AuthHomePage from "../features/identity/AuthHomePage";
import { AI_LEGACY_REDIRECTS, ROUTES } from "./routes";
import { capabilityAvailability, serverStateFromPlatformMetadata } from "../lib/capabilities";
import { useApplicationConfiguration } from "./configuration";
import type { CapabilityId } from "@/app/configuration";

const AppLayout = lazy(() => import("./AppLayout").then((module) => ({ default: module.AppLayout })));
const DashboardPage = lazy(() => import("../features/dashboard/DashboardPage"));
const CalendarPage = lazy(() => import("../features/calendar/CalendarPage"));
const MeetingsPage = lazy(() => import("../features/meetings/MeetingsPage"));
const MeetingDetailPage = lazy(() => import("../features/meetings/MeetingDetailPage"));
const ProjectsPage = lazy(() => import("../features/projects/ProjectsPage"));
const ProjectDetailPage = lazy(() => import("../features/projects/ProjectDetailPage"));
const IntegrationsPage = lazy(() => import("../features/integrations/IntegrationsPage"));
const ProfilePage = lazy(() => import("../features/identity/ProfilePage"));
const NotificationsPage = lazy(() => import("../features/notifications/NotificationsPage"));
const ObservabilityPage = lazy(() => import("../features/observability/ObservabilityPage"));
const ResetPasswordPage = lazy(() => import("../features/identity/ResetPasswordPage"));
const VerifyEmailPage = lazy(() => import("../features/identity/VerifyEmailPage"));
const AdminUsersPage = lazy(() => import("../features/admin/AdminUsersPage"));
const AdminPlatformPage = lazy(() => import("../features/admin/AdminPlatformPage"));
const AdminSettingsPage = lazy(() => import("../features/admin/AdminSettingsPage"));
const AiStudioLayout = lazy(() =>
    import("../features/ai/studio/AiStudioLayout").then((m) => ({ default: m.AiStudioLayout })),
);
const AiStudioPage = lazy(() => import("../features/ai/AiStudioPage"));
const AiModelsPage = lazy(() => import("../features/ai/models/AiModelsPage"));
const AiConversationsPage = lazy(() => import("../features/ai/conversations/AiConversationsPage"));
const AiUsagePage = lazy(() => import("../features/ai/usage/AiUsagePage"));
const RagView = lazy(() => import("../features/rag/RagView").then((m) => ({ default: m.default })));
const MemoryView = lazy(() => import("../features/memory/MemoryView").then((m) => ({ default: m.default })));
const AgentView = lazy(() => import("../features/agents/AgentView").then(({ default: View }) => ({
    default: function AgentRoute() {
        const { currentUser } = useAuth();
        return <View key={currentUser?.id} owner={currentUser?.id} />;
    },
})));

type ManagedRoute = {
    path: string;
    capability: CapabilityId;
    feature?: string;
    adminOnly?: boolean;
    Component: LazyExoticComponent<ComponentType>;
};

/** Nested AI Studio tabs; each route owns its capability and feature gate. */
const AI_STUDIO_ROUTES: readonly (Omit<ManagedRoute, "path" | "adminOnly"> & { path: string })[] = [
    { path: "", capability: "ai", feature: "ai", Component: AiStudioPage },
    { path: "models", capability: "ai", Component: AiModelsPage },
    { path: "rag", capability: "rag", feature: "rag", Component: RagView },
    { path: "memory", capability: "memory", feature: "memory", Component: MemoryView },
    { path: "agents", capability: "agent", feature: "agents", Component: AgentView },
    { path: "conversations", capability: "ai", Component: AiConversationsPage },
    { path: "usage", capability: "ai", Component: AiUsagePage },
];

/** Single source of truth for protected, capability-gated application routes. */
const MANAGED_ROUTES: ManagedRoute[] = [
    { path: ROUTES.dashboard, capability: "dashboard", Component: DashboardPage },
    { path: ROUTES.calendar, capability: "calendar", feature: "calendar", Component: CalendarPage },
    { path: ROUTES.meetings, capability: "meetings", feature: "meetings", Component: MeetingsPage },
    { path: ROUTES.meeting, capability: "meetings", feature: "meetings", Component: MeetingDetailPage },
    { path: ROUTES.projects, capability: "projects", Component: ProjectsPage },
    { path: ROUTES.project, capability: "projects", Component: ProjectDetailPage },
    { path: ROUTES.observability, capability: "observability", feature: "observability", adminOnly: true, Component: ObservabilityPage },
    { path: ROUTES.profile, capability: "profile", Component: ProfilePage },
    { path: ROUTES.notifications, capability: "notifications", Component: NotificationsPage },
    { path: ROUTES.adminUsers, capability: "admin", adminOnly: true, Component: AdminUsersPage },
    { path: ROUTES.adminPlatform, capability: "admin", adminOnly: true, Component: AdminPlatformPage },
    { path: ROUTES.adminSettings, capability: "admin", adminOnly: true, Component: AdminSettingsPage },
    { path: ROUTES.adminIntegrations, capability: "admin", adminOnly: true, Component: IntegrationsPage },
];

function PageLoader() {
    return (
        <div className="flex flex-col gap-6 p-4 md:p-6">
            <Skeleton className="h-[170px] w-full rounded-lg" />
            <div className="flex flex-col gap-4 md:flex-row">
                <Skeleton className="h-[168px] min-w-0 flex-1 rounded-lg" />
                <Skeleton className="h-[168px] min-w-0 flex-1 rounded-lg" />
                <Skeleton className="h-[168px] min-w-0 flex-1 rounded-lg" />
            </div>
            <Skeleton className="h-[260px] w-full rounded-2xl" />
        </div>
    );
}

function SuspensePage({ children }: { children: React.ReactNode }) {
    return <Suspense fallback={<PageLoader />}>{children}</Suspense>;
}

function NotFoundPage() {
    return (
        <div className="flex gap-4 items-center p-8">
            <h1>Page not found</h1>
            <Button render={<Link to={ROUTES.home} />} nativeButton={false} type="button">
                Back to home
            </Button>
        </div>
    );
}

function UnavailablePage({ message }: { message: string }) {
    return (
        <div className="flex gap-4 items-center p-8" role="status">
            <div className="min-w-0">
                <h1>Feature unavailable</h1>
                <p className="text-muted-foreground">{message}</p>
            </div>
            <Button render={<Link to={ROUTES.dashboard} />} nativeButton={false} type="button">
                Back to dashboard
            </Button>
        </div>
    );
}

function CapabilityPage({
    feature,
    capability,
    children,
}: {
    feature?: string;
    capability: CapabilityId;
    children: React.ReactNode;
}) {
    const { data, isPending, isError, refetch } = usePlatformMetadata();
    const configuration = useApplicationConfiguration();
    if (isPending) return <PageLoader />;
    if (isError) {
        return (
            <div className="flex gap-4 items-center p-8">
                <span role="alert">Could not load application settings.</span>
                <Button onClick={() => void refetch()} type="button">
                    Retry
                </Button>
            </div>
        );
    }
    const availability = capabilityAvailability(capability, configuration, serverStateFromPlatformMetadata(data));
    if (!availability.available) {
        return <UnavailablePage message={availability.reasons[0] ?? "This feature is disabled for this deployment."} />;
    }
    if (feature && data?.available_features?.includes(feature) !== true) {
        return <UnavailablePage message="This feature is not available in your current module pack." />;
    }
    return <SuspensePage>{children}</SuspensePage>;
}

type AuthState = {
    isReady: boolean;
    isAuthenticated: boolean;
    authStatus: "initializing" | "authenticated" | "anonymous" | "unavailable";
    retryAuth: () => Promise<unknown>;
    isAdmin: boolean;
};

function ManagedRouteElement({ route, auth }: { route: ManagedRoute; auth: AuthState }) {
    const page = (
        <SuspensePage>
            <route.Component />
        </SuspensePage>
    );
    if (route.adminOnly) {
        return (
            <CapabilityPage capability="admin">
                <ProtectedRoute
                    isReady={auth.isReady}
                    isAuthenticated={auth.isAuthenticated}
                    authStatus={auth.authStatus}
                    retryAuth={auth.retryAuth}
                    isAdmin={auth.isAdmin}
                    requireAdmin
                >
                    <CapabilityPage capability={route.capability} feature={route.feature}>
                        {page}
                    </CapabilityPage>
                </ProtectedRoute>
            </CapabilityPage>
        );
    }
    return (
        <CapabilityPage feature={route.feature} capability={route.capability}>
            {page}
        </CapabilityPage>
    );
}

export function AppRouter() {
    const auth = useAuth();

    return (
        <BrowserRouter>
            <Routes>
                <Route path={ROUTES.home} element={<AuthHomePage />} />
                <Route
                    path={ROUTES.resetPassword}
                    element={
                        <SuspensePage>
                            <ResetPasswordPage />
                        </SuspensePage>
                    }
                />
                <Route
                    path={ROUTES.verifyEmail}
                    element={
                        <SuspensePage>
                            <VerifyEmailPage />
                        </SuspensePage>
                    }
                />

                <Route
                    element={
                        <ProtectedRoute
                            isReady={auth.isReady}
                            isAuthenticated={auth.isAuthenticated}
                            authStatus={auth.authStatus}
                            retryAuth={auth.retryAuth}
                        >
                            <Suspense fallback={<PageLoader />}>
                                <AppLayout />
                            </Suspense>
                        </ProtectedRoute>
                    }
                >
                    {MANAGED_ROUTES.map((route) => (
                        <Route
                            key={route.path}
                            path={route.path}
                            element={<ManagedRouteElement route={route} auth={auth} />}
                        />
                    ))}
                    <Route
                        path={ROUTES.ai}
                        element={
                            <CapabilityPage capability="ai" feature="ai">
                                <SuspensePage>
                                    <AiStudioLayout />
                                </SuspensePage>
                            </CapabilityPage>
                        }
                    >
                        {AI_STUDIO_ROUTES.map((route) => {
                            const element = (
                                <CapabilityPage capability={route.capability} feature={route.feature}>
                                    <SuspensePage>
                                        <route.Component />
                                    </SuspensePage>
                                </CapabilityPage>
                            );
                            return route.path ? (
                                <Route key={route.path} path={route.path} element={element} />
                            ) : (
                                <Route key="overview" index element={element} />
                            );
                        })}
                    </Route>
                    {AI_LEGACY_REDIRECTS.map((redirect) => (
                        <Route
                            key={redirect.from}
                            path={redirect.from}
                            element={<Navigate to={redirect.to} replace />}
                        />
                    ))}
                    <Route
                        path={ROUTES.observabilityLegacy}
                        element={<Navigate to={ROUTES.observability} replace />}
                    />
                    <Route path={ROUTES.appRedirect} element={<Navigate to={ROUTES.dashboard} replace />} />
                </Route>

                <Route path="*" element={<NotFoundPage />} />
            </Routes>
        </BrowserRouter>
    );
}
