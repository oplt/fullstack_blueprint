import { notify } from "../lib/notify";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, matchPath, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, Menu } from "lucide-react";
import { useAuth } from "../features/identity/useAuth";
import { useIsMobile } from "../lib/use-mobile";
import { PageSearch } from "./PageSearch";
import { WorkspaceSidebar } from "./WorkspaceSidebar";
import { CalendarMenu, NotificationMenu } from "./WorkspaceMenus";
import { ThemeSelector } from "./ThemeSelector";
import { layoutContentClass, layoutVariantForPath } from "./layoutVariants";
import { getProject, listProjects } from "@/features/projects/api";
import { getMeeting } from "@/features/meetings/api";
import { queryKeys } from "../lib/queryKeys";
import { ROUTES } from "./routes";
import { LanguageSelector } from "../components/LanguageSelector";
import { Button } from "../components/ui/button";
import { Sheet, SheetContent } from "../components/ui/sheet";
import { SkipToContentLink } from "../components/ui/SkipToContentLink";
import { RouteErrorBoundary } from "./RouteErrorBoundary";
import { useApplicationConfiguration } from "./configuration";
import { useNavigation } from "./navigation/useNavigation";
import { getActiveSectionTab, useSectionTabs } from "./navigation/sections";
import { AiAssistantProvider } from "@/features/ai/workspace/AiAssistantContext";
import { AiAssistantHost } from "@/features/ai/workspace/AiAssistantHost";
import { AiConversationsProvider } from "@/features/ai/workspace/conversationStore";

const SIDEBAR_KEY = "blueprint.sidebar.collapsed";

// eslint-disable-next-line complexity
function ShellPageTitle({ pathname, title }: { pathname: string; title: string }) {
    if (
        matchPath({ path: ROUTES.dashboard, end: true }, pathname) ||
        matchPath({ path: ROUTES.calendar, end: true }, pathname) ||
        matchPath({ path: ROUTES.projects, end: false }, pathname) ||
        matchPath({ path: ROUTES.profile, end: true }, pathname) ||
        matchPath({ path: ROUTES.observability, end: true }, pathname) ||
        matchPath({ path: ROUTES.admin, end: true }, pathname) ||
        matchPath({ path: ROUTES.adminUsers, end: true }, pathname) ||
        matchPath({ path: ROUTES.adminSettings, end: true }, pathname) ||
        matchPath({ path: ROUTES.adminIntegrations, end: true }, pathname) ||
        matchPath({ path: ROUTES.ai, end: false }, pathname) ||
        matchPath({ path: ROUTES.memory, end: true }, pathname) ||
        matchPath({ path: ROUTES.agent, end: true }, pathname) ||
        matchPath({ path: ROUTES.rag, end: true }, pathname) ||
        matchPath({ path: ROUTES.project }, pathname)
    )
        return null;
    return <h1 className="truncate text-base/6 font-semibold">{title}</h1>;
}
function OptionalNotificationMenu({ enabled }: { enabled: boolean }) {
    return enabled ? <NotificationMenu /> : null;
}
function readPreference(key: string): string | undefined {
    try {
        return window.localStorage.getItem(key) ?? undefined;
    } catch {
        return undefined;
    }
}
function writePreference(key: string, value: string) {
    try {
        window.localStorage.setItem(key, value);
    } catch {
        /* optional persistence */
    }
}
function uniqueByPath<T extends { path: string }>(items: T[]): T[] {
    const seen = new Set<string>();
    return items.filter((item) => {
        if (seen.has(item.path)) return false;
        seen.add(item.path);
        return true;
    });
}

const BREADCRUMB_LABELS: Record<string, string> = {
    dashboard: "Dashboard",
    calendar: "Calendar",
    meetings: "Meetings",
    projects: "Projects",
    profile: "Profile",
    ai: "AI Studio",
    admin: "Administration",
    users: "Users",
    settings: "Settings",
    integrations: "Integrations",
    observability: "Observability",
    notifications: "Notifications",
};
const BREADCRUMB_LINK_PREFIXES = new Set(["/dashboard", "/calendar", "/meetings", "/projects", "/profile", "/ai"]);

function breadcrumbLabel(segment: string): string {
    return BREADCRUMB_LABELS[segment] ?? segment.replaceAll("-", " ");
}

export function BreadcrumbTrail({
    crumbs,
    projectName,
    meetingTitle,
    workspaceLabel,
    ariaLabel,
}: {
    crumbs: string[];
    projectName?: string;
    meetingTitle?: string;
    workspaceLabel: string;
    ariaLabel: string;
}) {
    return (
        <nav
            aria-label={ariaLabel}
            className="hidden items-center gap-1 truncate text-xs text-muted-foreground sm:flex"
        >
            <Link to={ROUTES.dashboard} className="shrink-0 hover:text-foreground">
                {workspaceLabel}
            </Link>
            {crumbs.map((crumb, index) => {
                const path = `/${crumbs.slice(0, index + 1).join("/")}`;
                const isProjectId = crumbs[index - 1] === "projects";
                const isMeetingId = crumbs[index - 1] === "meetings";
                const label = isProjectId
                    ? (projectName ?? "Project")
                    : isMeetingId
                      ? (meetingTitle ?? "Meeting")
                      : breadcrumbLabel(crumb);
                const current = index === crumbs.length - 1;
                const canNavigate = BREADCRUMB_LINK_PREFIXES.has(path);
                return (
                    <span key={`${path}-${crumb}`} className="flex min-w-0 items-center gap-1">
                        <span aria-hidden="true">/</span>
                        {current || !canNavigate ? (
                            <span className="truncate text-foreground">{label}</span>
                        ) : (
                            <Link to={path} className="truncate hover:text-foreground">
                                {label}
                            </Link>
                        )}
                    </span>
                );
            })}
        </nav>
    );
}

function useShellChrome(pathname: string, search: string) {
    const { t } = useTranslation();
    const navigation = useNavigation();
    const settingsTabs = useSectionTabs("settings");
    const administrationTabs = useSectionTabs("administration");
    const sectionTab = getActiveSectionTab(pathname, [...settingsTabs, ...administrationTabs], search);
    const commands = uniqueByPath([...settingsTabs, ...administrationTabs, ...navigation.leaves]);
    const title = sectionTab?.label ?? navigation.activeLabel ?? t("navigation.workspace");
    return { navigation, commands, title };
}
// eslint-disable-next-line complexity
export function AppLayout() {
    const location = useLocation();
    const navigate = useNavigate();
    const { logout } = useAuth();
    const { t } = useTranslation();
    const isMobile = useIsMobile();
    const applicationConfiguration = useApplicationConfiguration();
    const { navigation, commands, title } = useShellChrome(location.pathname, location.search);
    const projectsEnabled = navigation.visiblePaths.has(ROUTES.projects);
    const calendarEnabled = true;
    const notificationsEnabled = true;
    const [collapsed, setCollapsed] = useState(() => readPreference(SIDEBAR_KEY) === "true");
    const projectQuery = useQuery({
        queryKey: queryKeys.projects.all,
        queryFn: ({ signal }) => listProjects({ signal }),
        enabled: projectsEnabled,
        staleTime: 60_000,
    });
    useEffect(() => {
        writePreference(SIDEBAR_KEY, String(collapsed));
    }, [collapsed]);
    const crumbs = location.pathname.split("/").filter(Boolean);
    const projectId = location.pathname.match(/^\/projects\/([^/]+)/)?.[1];
    const meetingId = location.pathname.match(/^\/meetings\/([^/]+)/)?.[1];
    const projectDetailQuery = useQuery({
        queryKey: queryKeys.projects.detail(projectId ?? ""),
        queryFn: ({ signal }) => getProject(projectId!, { signal }),
        enabled: Boolean(projectId),
        staleTime: 60_000,
    });
    const meetingQuery = useQuery({
        queryKey: queryKeys.meetings.detail(meetingId ?? ""),
        queryFn: ({ signal }) => getMeeting(meetingId!, { signal }),
        enabled: Boolean(meetingId),
        staleTime: 30_000,
    });
    const projectName =
        projectDetailQuery.data?.name ?? projectQuery.data?.items?.find((project) => project.id === projectId)?.name;
    async function signOut() {
        try {
            await logout();
            navigate("/", { replace: true });
        } catch {
            notify({ message: t("status.couldNotSignOut"), severity: "error" });
        }
    }
    const sidebarProps = {
        name: applicationConfiguration.appName,
        workspace: navigation.workspace,
        management: navigation.management,
        signOut,
    };
    return (
        <AiAssistantProvider>
            <AiConversationsProvider>
                <div
                    className="min-h-screen bg-background text-foreground [--shell-sidebar-width:var(--sidebar-width)] data-[collapsed=true]:[--shell-sidebar-width:var(--sidebar-collapsed-width)]"
                    data-collapsed={collapsed}
                >
                    <SkipToContentLink />
                    <aside className="fixed inset-y-0 left-0 z-(--z-sidebar) hidden w-(--shell-sidebar-width) flex-col border-r border-sidebar-border bg-sidebar text-sidebar-foreground transition-[width] duration-(--motion-normal) ease-ui md:flex">
                        <WorkspaceSidebar {...sidebarProps} collapsed={collapsed} />
                    </aside>
                    <div className="min-w-0 transition-[padding-inline-start] duration-(--motion-normal) ease-ui md:ps-(--shell-sidebar-width)">
                        <header className="sticky top-0 z-(--z-sticky) flex min-h-(--header-height) min-w-0 flex-wrap items-center gap-1 border-b border-border bg-background/90 px-2 py-1 backdrop-blur sm:gap-3 sm:px-6">
                            {isMobile && <MobileNavigation {...sidebarProps} />}
                            <Button
                                variant="ghost"
                                size="icon-sm"
                                className="hidden md:block"
                                aria-label={t(collapsed ? "navigation.expandSidebar" : "navigation.collapseSidebar")}
                                onClick={() => setCollapsed((value) => !value)}
                            >
                                {collapsed ? <ChevronRight aria-hidden="true" /> : <ChevronLeft aria-hidden="true" />}
                            </Button>
                            <div className="min-w-0 flex-1">
                                <BreadcrumbTrail
                                    crumbs={crumbs}
                                    projectName={projectName}
                                    meetingTitle={meetingQuery.data?.title}
                                    workspaceLabel={t("navigation.workspace")}
                                    ariaLabel={t("navigation.breadcrumb")}
                                />
                                <ShellPageTitle pathname={location.pathname} title={title} />
                            </div>
                            <PageSearch pages={commands} />
                            {calendarEnabled && <CalendarMenu />}
                            <OptionalNotificationMenu enabled={notificationsEnabled} />
                            <LanguageSelector compact />
                            <ThemeSelector />
                        </header>
                        <main
                            id="main-content"
                            tabIndex={-1}
                            className={layoutContentClass(
                                layoutVariantForPath(location.pathname, applicationConfiguration.layoutVariants),
                            )}
                        >
                            <AiAssistantHost />
                            <RouteErrorBoundary key={location.pathname}>
                                <Outlet />
                            </RouteErrorBoundary>
                        </main>
                    </div>
                </div>
            </AiConversationsProvider>
        </AiAssistantProvider>
    );
}
function MobileNavigation(props: Omit<React.ComponentProps<typeof WorkspaceSidebar>, "collapsed" | "close">) {
    const { t } = useTranslation();
    const [open, setOpen] = useState(false);
    return (
        <>
            <Button
                variant="ghost"
                size="icon-sm"
                className="md:hidden"
                aria-label={t("navigation.openNavigation")}
                onClick={() => setOpen(true)}
                type="button"
            >
                <Menu aria-hidden="true" />
            </Button>
            <Sheet open={open} onOpenChange={setOpen}>
                <SheetContent side="left" title={t("navigation.main")} description={t("navigation.workspace")}>
                    <WorkspaceSidebar {...props} collapsed={false} close={() => setOpen(false)} />
                </SheetContent>
            </Sheet>
        </>
    );
}
