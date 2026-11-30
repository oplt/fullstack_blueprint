import { Bell, CalendarDays } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Link, useLocation } from "react-router-dom";
import { ROUTES } from "./routes";
import { useNotifications } from "../features/notifications/useNotifications";
import { Button } from "../components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "../components/ui/popover";
import { NotificationNavBadge } from "./NotificationNavBadge";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "../components/ui/tooltip";

export function CalendarMenu() {
    const { pathname } = useLocation();
    const { t } = useTranslation();
    const active = pathname === ROUTES.calendar || pathname.startsWith(`${ROUTES.calendar}/`);
    return (
        <TooltipProvider>
            <Tooltip>
                <TooltipTrigger
                    render={
                        <Button
                            render={<Link to={ROUTES.calendar} />}
                            nativeButton={false}
                            variant="ghost"
                            size="icon-sm"
                            aria-label={t("navigation.calendar")}
                            aria-current={active ? "page" : undefined}
                            className={active ? "bg-muted text-foreground" : undefined}
                        />
                    }
                >
                    <CalendarDays aria-hidden="true" className="size-5" />
                </TooltipTrigger>
                <TooltipContent>{t("navigation.calendar")}</TooltipContent>
            </Tooltip>
        </TooltipProvider>
    );
}

export function NotificationMenu() {
    const { data: notifications, isLoading, isError } = useNotifications();
    const { t } = useTranslation();
    const unread = notifications?.filter((item) => !item.is_read).length ?? 0;
    return (
        <Popover>
            <PopoverTrigger
                render={<Button variant="ghost" size="icon-sm" aria-label={t("navigation.openNotificationCenter")} />}
            >
                <NotificationNavBadge unreadCount={unread}>
                    <Bell className="size-5" />
                </NotificationNavBadge>
            </PopoverTrigger>
            <PopoverContent align="end" className="w-80 p-4">
                <div className="flex items-center justify-between">
                    <h2 className="font-semibold">{t("navigation.notifications")}</h2>
                    <span className="text-xs/4 text-muted-foreground">{t("status.unread", { count: unread })}</span>
                </div>
                {isLoading ? (
                    <p role="status" className="py-4 text-sm/5 text-muted-foreground">
                        {t("status.loadingNotifications")}
                    </p>
                ) : isError ? (
                    <p role="status" className="py-4 text-sm/5 text-muted-foreground">
                        {t("status.notificationLoadFailed")}
                    </p>
                ) : (
                    <p className="py-4 text-sm/5 text-muted-foreground">
                        {t(notifications?.length ? "status.reviewNotifications" : "status.allCaughtUp")}
                    </p>
                )}
                <Link
                    to={`${ROUTES.profile}?tab=notifications`}
                    className="text-sm/5 font-medium text-primary hover:underline"
                >
                    {t("navigation.openNotificationCenter")}
                </Link>
            </PopoverContent>
        </Popover>
    );
}
