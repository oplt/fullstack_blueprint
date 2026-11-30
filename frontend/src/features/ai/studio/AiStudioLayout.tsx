import { Outlet } from "react-router-dom";
import { PageShell } from "@/components/PageLayout";
import { AiStudioTabs } from "./AiStudioTabs";

/** Composition and navigation layer only; feature modules own their logic. */
export function AiStudioLayout() {
    return (
        <>
            <PageShell width="wide">
                <AiStudioTabs />
            </PageShell>
            <Outlet />
        </>
    );
}
