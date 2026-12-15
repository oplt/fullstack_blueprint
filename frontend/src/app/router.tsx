import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { lazy, Suspense, type ComponentType, type LazyExoticComponent } from "react";
import { useEffect } from "react";
import { BrowserRouter, Link, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { ProtectedRoute } from "./ProtectedRoute";
import { useAuth } from "../features/identity/useAuth";
import AuthHomePage from "../features/identity/AuthHomePage";
import { AI_LEGACY_REDIRECTS, ROUTES } from "./routes";
import { sendFrontendTelemetry } from "../lib/webVitals";

const AppLayout = lazy(() => import("./AppLayout").then((module) => ({ default: module.AppLayout })));
const DashboardPage = lazy(() => import("./dashboard/DashboardPage"));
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
const AgentView = lazy(() =>
    import("../features/agents/AgentView").then(({ default: View }) => ({
        default: function AgentRoute() {
            const { currentUser } = useAuth();
            return <View key={currentUser?.id} owner={currentUser?.id} />;
        },
    })),
);

type ManagedRoute = {
    path: string;
    adminOnly?: boolean;
    Component: LazyExoticComponent<ComponentType>;
};

/** Nested AI Studio routes. */
const AI_STUDIO_ROUTES: readonly (Omit<ManagedRoute, "path" | "adminOnly"> & { path: string })[] = [
    { path: "", Component: AiStudioPage },
    { path: "models", Component: AiModelsPage },
    { path: "rag", Component: RagView },
    { path: "memory", Component: MemoryView },
    { path: "agents", Component: AgentView },
    { path: "conversations", Component: AiConversationsPage },
    { path: "usage", Component: AiUsagePage },
];

/** Single source of truth for authenticated application routes. */
const MANAGED_ROUTES: ManagedRoute[] = [
    { path: ROUTES.dashboard, Component: DashboardPage },
    { path: ROUTES.calendar, Component: CalendarPage },
    { path: ROUTES.meetings, Component: MeetingsPage },
    { path: ROUTES.meeting, Component: MeetingDetailPage },
    { path: ROUTES.projects, Component: ProjectsPage },
    { path: ROUTES.project, Component: ProjectDetailPage },
    {
        path: ROUTES.observability,
        adminOnly: true,
        Component: ObservabilityPage,
    },
    { path: ROUTES.profile, Component: ProfilePage },
    { path: ROUTES.integrations, Component: IntegrationsPage },
    { path: ROUTES.notifications, Component: NotificationsPage },
    { path: ROUTES.admin, adminOnly: true, Component: AdminUsersPage },
    { path: ROUTES.adminUsers, adminOnly: true, Component: AdminUsersPage },
    {
        path: ROUTES.adminSettings,
        adminOnly: true,
        Component: AdminSettingsPage,
    },
    {
        path: ROUTES.adminIntegrations,
        adminOnly: true,
        Component: IntegrationsPage,
    },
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

function FrontendRouteTelemetry() {
    const location = useLocation();

    useEffect(() => {
        sendFrontendTelemetry({ event_type: "page_view" });
    }, [location.pathname]);

    return null;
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
    if (!route.adminOnly) return page;
    return (
        <ProtectedRoute
            isReady={auth.isReady}
            isAuthenticated={auth.isAuthenticated}
            authStatus={auth.authStatus}
            retryAuth={auth.retryAuth}
            isAdmin={auth.isAdmin}
            requireAdmin
        >
            {page}
        </ProtectedRoute>
    );
}

export function AppRouter() {
    const auth = useAuth();

    return (
        <BrowserRouter>
            <FrontendRouteTelemetry />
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
                            <SuspensePage>
                                <AiStudioLayout />
                            </SuspensePage>
                        }
                    >
                        {AI_STUDIO_ROUTES.map((route) => {
                            const element = (
                                <SuspensePage>
                                    <route.Component />
                                </SuspensePage>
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
                    <Route path={ROUTES.observabilityLegacy} element={<Navigate to={ROUTES.observability} replace />} />
                    <Route path={ROUTES.appRedirect} element={<Navigate to={ROUTES.dashboard} replace />} />
                </Route>

                <Route path="*" element={<NotFoundPage />} />
            </Routes>
        </BrowserRouter>
    );
}
