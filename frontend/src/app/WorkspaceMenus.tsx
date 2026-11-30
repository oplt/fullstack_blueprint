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
                            variant="ghost"
                            size="icon-sm"
                            aria-label={t("navigation.calendar")}
                            aria-current={active ? "page" : undefined}
                            className={active ? "bg-muted text-foreground" : undefined}
                        />
                    }
                >
                    <CalendarDays aria-hidden="true" className="size-(--icon-size-lg)" />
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
                    <Bell className="size-(--icon-size-lg)" />
                </NotificationNavBadge>
            </PopoverTrigger>
            <PopoverContent align="end" className="w-80 p-ui-md">
                <div className="flex items-center justify-between">
                    <h2 className="font-semibold">{t("navigation.notifications")}</h2>
                    <span className="text-body-sm text-muted-foreground">{t("status.unread", { count: unread })}</span>
                </div>
                {isLoading ? (
                    <p role="status" className="py-ui-md text-body-md text-muted-foreground">
                        {t("status.loadingNotifications")}
                    </p>
                ) : isError ? (
                    <p role="status" className="py-ui-md text-body-md text-muted-foreground">
                        {t("status.notificationLoadFailed")}
                    </p>
                ) : (
                    <p className="py-ui-md text-body-md text-muted-foreground">
                        {t(notifications?.length ? "status.reviewNotifications" : "status.allCaughtUp")}
                    </p>
                )}
                <Link
                    to={`${ROUTES.profile}?tab=notifications`}
                    className="text-body-md font-medium text-primary hover:underline"
                >
                    {t("navigation.openNotificationCenter")}
                </Link>
            </PopoverContent>
        </Popover>
    );
}
