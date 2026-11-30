import { ChevronDown, ChevronRight, ChevronsUpDown, FolderKanban, LogOut, X } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";

import { useAuth } from "../features/identity/useAuth";
import { useUserProfile } from "../features/identity/useUserProfile";
import { useApplicationConfiguration } from "./configuration";
import { ROUTES } from "./routes";
import type { ResolvedNavigationItem } from "./navigation/types";
import type { Project } from "@/features/projects/api";
import { getInitials } from "@/lib/formatters";
import { Avatar, AvatarFallback, AvatarImage } from "../components/ui/avatar";
import { Button } from "../components/ui/button";
import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuItem,
    DropdownMenuTrigger,
} from "../components/ui/dropdown-menu";

type SidebarProps = {
    collapsed: boolean;
    projectsEnabled: boolean;
    name: string;
    workspace: ResolvedNavigationItem[];
    management: ResolvedNavigationItem[];
    projects: Project[];
    project?: Project;
    close?: () => void;
    select: (project: Project) => void;
    signOut: () => void;
};

function ProjectSelector({ projects, project, select }: Pick<SidebarProps, "projects" | "project" | "select">) {
    const { t } = useTranslation();
    return (
        <DropdownMenu>
            <DropdownMenuTrigger render={<Button variant="ghost" className="ui-sidebar-project" />}>
                <FolderKanban aria-hidden="true" />
                <span className="min-w-0 flex-1 truncate">{project?.name ?? t("status.selectProject")}</span>
                <ChevronRight aria-hidden="true" />
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start" className="ui-sidebar-project-menu">
                {projects.slice(0, 8).map((item) => (
                    <DropdownMenuItem key={item.id} onClick={() => select(item)}>
                        {item.name}
                    </DropdownMenuItem>
                ))}
                {!projects.length && <p className="ui-sidebar-no-projects">{t("status.noProjects")}</p>}
                <DropdownMenuItem render={<Link to={ROUTES.projects} />} className="text-primary">
                    {t("status.viewAllProjects")}
                </DropdownMenuItem>
            </DropdownMenuContent>
        </DropdownMenu>
    );
}

function AccountAvatar() {
    const { currentUser } = useAuth();
    const { data: profile } = useUserProfile();
    return (
        <Avatar>
            <AvatarImage src={profile?.avatar_url ?? undefined} alt="" />
            <AvatarFallback>
                {currentUser ? getInitials(currentUser.full_name, currentUser.email) : null}
            </AvatarFallback>
        </Avatar>
    );
}

function AccountIdentity() {
    const { t } = useTranslation();
    const { currentUser, isAdmin } = useAuth();
    const name = currentUser?.full_name ?? currentUser?.email ?? t("status.profile");
    return (
        <span className="min-w-0 flex-1 text-left">
            <span className="block truncate text-body-md">{name}</span>
            <span className="block truncate ds-muted-caption">
                {isAdmin ? t("sidebar.administrator") : t("sidebar.member")}
            </span>
        </span>
    );
}

function SidebarAccount({ collapsed, signOut, close }: Pick<SidebarProps, "collapsed" | "signOut" | "close">) {
    const { t } = useTranslation();
    return (
        <div className="ui-sidebar-account">
            <DropdownMenu>
                <DropdownMenuTrigger
                    render={
                        <Button
                            variant="ghost"
                            type="button"
                            className="ui-sidebar-account-trigger"
                            aria-label={t("navigation.openAccountMenu")}
                        />
                    }
                >
                    <AccountAvatar />
                    {!collapsed && <AccountIdentity />}
                    {!collapsed && <ChevronsUpDown aria-hidden="true" className="ui-sidebar-account-chevron" />}
                </DropdownMenuTrigger>
                <DropdownMenuContent align="start" side="top" className="ui-sidebar-account-menu">
                    <DropdownMenuItem render={<Link to={ROUTES.profile} onClick={close} />}>
                        {t("sidebar.profile")}
                    </DropdownMenuItem>
                    <DropdownMenuItem onClick={signOut} className="gap-ui-xs">
                        <LogOut aria-hidden="true" className="size-(--icon-size-compact)" />
                        {t("actions.signOut")}
                    </DropdownMenuItem>
                </DropdownMenuContent>
            </DropdownMenu>
        </div>
    );
}

function SidebarLeaf({
    item,
    collapsed,
    close,
}: {
    item: ResolvedNavigationItem;
    collapsed: boolean;
    close?: () => void;
}) {
    const Icon = item.icon;
    return (
        <Link
            to={item.path}
            onClick={close}
            aria-label={item.label}
            title={collapsed ? item.label : undefined}
            aria-current={item.active ? "page" : undefined}
            className="ui-sidebar-link"
        >
            <Icon aria-hidden="true" />
            {!collapsed && <span className="min-w-0 truncate">{item.label}</span>}
        </Link>
    );
}

function SidebarParent({
    item,
    collapsed,
    close,
}: {
    item: ResolvedNavigationItem;
    collapsed: boolean;
    close?: () => void;
}) {
    const [expanded, setExpanded] = useState<boolean | null>(null);
    const open = expanded ?? item.active;
    const Icon = item.icon;

    if (collapsed) {
        return (
            <Link
                to={item.path}
                onClick={close}
                aria-label={item.label}
                title={item.label}
                aria-current={item.active ? "page" : undefined}
                className="ui-sidebar-link"
            >
                <Icon aria-hidden="true" />
            </Link>
        );
    }

    const panelId = `sidebar-panel-${item.id}`;
    return (
        <div className="ui-sidebar-parent-group">
            <Button
                variant="ghost"
                type="button"
                className="ui-sidebar-parent"
                aria-expanded={open}
                aria-controls={panelId}
                onClick={() => setExpanded(!open)}
            >
                <Icon aria-hidden="true" />
                <span className="min-w-0 flex-1 truncate text-left">{item.label}</span>
                {open ? (
                    <ChevronDown aria-hidden="true" className="ui-sidebar-chevron" />
                ) : (
                    <ChevronRight aria-hidden="true" className="ui-sidebar-chevron" />
                )}
            </Button>
            {open && item.children && (
                <div id={panelId} className="ui-sidebar-subnav">
                    {item.children.map((child) => (
                        <SidebarLeaf key={child.id} item={child} collapsed={false} close={close} />
                    ))}
                </div>
            )}
        </div>
    );
}

function SidebarGroup({
    label,
    items,
    collapsed,
    close,
}: {
    label: string;
    items: ResolvedNavigationItem[];
    collapsed: boolean;
    close?: () => void;
}) {
    if (!items.length) return null;
    return (
        <div className="ui-sidebar-group">
            <p className={collapsed ? "sr-only" : "ui-sidebar-group-label"}>{label}</p>
            {items.map((item) =>
                item.children?.length ? (
                    <SidebarParent key={item.id} item={item} collapsed={collapsed} close={close} />
                ) : (
                    <SidebarLeaf key={item.id} item={item} collapsed={collapsed} close={close} />
                ),
            )}
        </div>
    );
}

export function WorkspaceSidebar(props: SidebarProps) {
    const { t } = useTranslation();
    const { branding } = useApplicationConfiguration();
    const { collapsed, name, close } = props;
    return (
        <>
            <div className="px-ui-md">
                <div className="ui-sidebar-head">
                    <Link to={ROUTES.dashboard} aria-label={name} className="ui-sidebar-brand">
                        {branding.logo && (
                            <img src={branding.logo} alt={branding.logoAlt ?? name} className="ui-sidebar-logo" />
                        )}
                        {collapsed ? name.slice(0, 1) : name}
                    </Link>
                    <Button
                        variant="ghost"
                        size="icon"
                        className="md:hidden"
                        aria-label={t("navigation.closeNavigation")}
                        onClick={close}
                        type="button"
                    >
                        <X aria-hidden="true" />
                    </Button>
                </div>
                {props.projectsEnabled && !collapsed && (
                    <ProjectSelector projects={props.projects} project={props.project} select={props.select} />
                )}
            </div>
            <nav aria-label={t("navigation.main")} className="ui-sidebar-nav">
                <SidebarGroup
                    label={t("sidebar.workspace")}
                    items={props.workspace}
                    collapsed={collapsed}
                    close={close}
                />
                <SidebarGroup
                    label={t("sidebar.management")}
                    items={props.management}
                    collapsed={collapsed}
                    close={close}
                />
            </nav>
            <SidebarAccount collapsed={collapsed} signOut={props.signOut} close={close} />
        </>
    );
}
