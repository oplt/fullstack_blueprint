import { ChevronDown, ChevronRight, LogOut, X } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";

import { useAuth } from "../features/identity/useAuth";
import { useUserProfile } from "../features/identity/useUserProfile";
import { useApplicationConfiguration } from "./configuration";
import { ROUTES } from "./routes";
import type { ResolvedNavigationItem } from "./navigation/types";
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
    name: string;
    workspace: ResolvedNavigationItem[];
    management: ResolvedNavigationItem[];
    close?: () => void;
    signOut: () => void;
};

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
            <span className="block truncate text-sm/5">{name}</span>
            <span className="block truncate text-xs text-muted-foreground">
                {isAdmin ? t("sidebar.administrator") : t("sidebar.member")}
            </span>
        </span>
    );
}

function SidebarAccount({ collapsed, signOut, close }: Pick<SidebarProps, "collapsed" | "signOut" | "close">) {
    const { t } = useTranslation();
    return (
        <div className="border-t border-sidebar-border p-3">
            <div className={collapsed ? "flex flex-col items-center gap-1" : "flex items-center gap-1"}>
                <DropdownMenu>
                    <DropdownMenuTrigger
                        render={
                            <Button
                                variant="ghost"
                                type="button"
                                className={
                                    collapsed
                                        ? "flex w-full items-center justify-center rounded-sm p-2 hover:bg-sidebar-accent"
                                        : "flex min-w-0 flex-1 items-center gap-3 rounded-sm p-2 text-left hover:bg-sidebar-accent"
                                }
                                aria-label={t("navigation.openAccountMenu")}
                            />
                        }
                    >
                        <AccountAvatar />
                        {!collapsed && <AccountIdentity />}
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="start" side="top" className="w-(--sidebar-width)">
                        <DropdownMenuItem render={<Link to={ROUTES.profile} onClick={close} />}>
                            {t("sidebar.profile")}
                        </DropdownMenuItem>
                    </DropdownMenuContent>
                </DropdownMenu>
                <Button
                    variant="ghost"
                    size="icon-sm"
                    type="button"
                    className="shrink-0"
                    aria-label={t("actions.signOut")}
                    title={collapsed ? t("actions.signOut") : undefined}
                    onClick={signOut}
                >
                    <LogOut aria-hidden="true" />
                </Button>
            </div>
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
            className="flex items-center gap-3 rounded-sm px-3 py-2 text-sm/5 text-sidebar-foreground hover:bg-sidebar-accent min-h-11"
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
                className="flex items-center gap-3 rounded-sm px-3 py-2 text-sm/5 text-sidebar-foreground hover:bg-sidebar-accent min-h-11"
            >
                <Icon aria-hidden="true" />
            </Link>
        );
    }

    const panelId = `sidebar-panel-${item.id}`;
    return (
        <div className="space-y-1">
            <Button
                variant="ghost"
                type="button"
                className="w-full justify-start gap-3 px-3 py-2 text-sm/5 text-sidebar-foreground hover:bg-sidebar-accent min-h-11"
                aria-expanded={open}
                aria-controls={panelId}
                onClick={() => setExpanded(!open)}
            >
                <Icon aria-hidden="true" />
                <span className="min-w-0 flex-1 truncate text-left">{item.label}</span>
                {open ? (
                    <ChevronDown aria-hidden="true" className="ms-auto size-3.5 shrink-0" />
                ) : (
                    <ChevronRight aria-hidden="true" className="ms-auto size-3.5 shrink-0" />
                )}
            </Button>
            {open && item.children && (
                <div id={panelId} className="ms-4 space-y-1 border-s border-sidebar-border ps-2">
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
        <div className="space-y-1">
            <p className={collapsed ? "sr-only" : "px-3 pb-2 text-xs/4 font-medium uppercase text-muted-foreground"}>
                {label}
            </p>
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
            <div className="px-4">
                <div className="flex h-(--header-height) items-center justify-between">
                    <Link
                        to={ROUTES.dashboard}
                        aria-label={name}
                        className="flex min-w-0 items-center gap-2 truncate text-sm/5 tracking-[-0.28px] font-medium"
                    >
                        {branding.logo && (
                            <img
                                src={branding.logo}
                                alt={branding.logoAlt ?? name}
                                className="size-7 shrink-0 rounded-sm object-contain"
                            />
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
            </div>
            <nav aria-label={t("navigation.main")} className="flex-1 min-h-0 overflow-y-auto space-y-1 px-2">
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
