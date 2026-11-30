import { useTranslation } from "react-i18next";
import { Link, useLocation } from "react-router-dom";

import { getActiveSectionTab, useSectionTabs, type SectionId } from "./sections";

export function SectionNav({ section }: { section: SectionId }) {
    const location = useLocation();
    const { t } = useTranslation();
    const tabs = useSectionTabs(section);
    if (!tabs.length) return null;

    const activeTab = getActiveSectionTab(location.pathname, tabs, location.search) ?? tabs[0];
    const labelKey = section === "settings" ? "navigation.settingsNavigation" : "navigation.administrationNavigation";
    return (
        <nav
            aria-label={t(labelKey)}
            className="mb-ui-md w-full min-w-0 overflow-x-auto border-b border-border"
        >
            <div className="flex w-fit items-center gap-ui-xxs">
                {tabs.map((item) => {
                    const active = item.id === activeTab.id;
                    return (
                        <Link
                            key={item.path}
                            to={`${item.path}${item.search ?? ""}`}
                            aria-current={active ? "page" : undefined}
                            className={`shrink-0 border-b-2 px-ui-sm py-ui-xs text-body-md font-medium transition-colors ${active ? "border-primary text-foreground" : "border-transparent text-muted-foreground hover:text-foreground"}`}
                        >
                            {item.label}
                        </Link>
                    );
                })}
            </div>
        </nav>
    );
}
