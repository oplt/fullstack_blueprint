import { useTranslation } from "react-i18next";
import { Link, useLocation } from "react-router-dom";

import { TAB_STRIP_CLASS } from "../../components/ui/tabs";
import { getActiveSectionTab, useSectionTabs, type SectionId } from "./sections";

export function SectionNav({ section }: { section: SectionId }) {
    const location = useLocation();
    const { t } = useTranslation();
    const tabs = useSectionTabs(section);
    if (!tabs.length) return null;

    const activeTab = getActiveSectionTab(location.pathname, tabs, location.search) ?? tabs[0];
    const labelKey = section === "settings" ? "navigation.settingsNavigation" : "navigation.administrationNavigation";
    return (
        <div className={`${TAB_STRIP_CLASS} mb-4 w-full`}>
            <nav aria-label={t(labelKey)} className="w-full border-b border-border">
                <div className="flex w-fit items-center gap-1">
                    {tabs.map((item) => {
                        const active = item.id === activeTab.id;
                        return (
                            <Link
                                key={item.path}
                                to={`${item.path}${item.search ?? ""}`}
                                aria-current={active ? "page" : undefined}
                                className={`shrink-0 whitespace-nowrap border-b-2 px-3 py-2 text-sm/5 font-medium transition-colors ${active ? "border-primary text-foreground" : "border-transparent text-muted-foreground hover:text-foreground"}`}
                            >
                                {item.label}
                            </Link>
                        );
                    })}
                </div>
            </nav>
        </div>
    );
}
