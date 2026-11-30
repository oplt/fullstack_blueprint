import { Link, useLocation } from "react-router-dom";
import { cn } from "@/lib/utils";
import { isAiStudioTabActive, useAiStudioTabs } from "./aiStudioTabs";

export function AiStudioTabs() {
    const tabs = useAiStudioTabs();
    const { pathname } = useLocation();
    if (!tabs.length) return null;

    return (
        <nav aria-label="AI Studio sections" className="w-full min-w-0 overflow-x-auto border-b border-border">
            <div className="flex w-fit items-center gap-1">
                {tabs.map((tab) => {
                    const active = isAiStudioTabActive(pathname, tab);
                    return (
                        <Link
                            key={tab.id}
                            to={tab.path}
                            aria-current={active ? "page" : undefined}
                            className={cn(
                                "shrink-0 border-b-2 px-3 py-2 text-sm/5 font-medium transition-colors",
                                active
                                    ? "border-primary text-foreground"
                                    : "border-transparent text-muted-foreground hover:text-foreground",
                            )}
                        >
                            {tab.label}
                        </Link>
                    );
                })}
            </div>
        </nav>
    );
}
