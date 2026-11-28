import { useState } from "react";
import type { EmailTemplate } from "@/features/notifications/emailTemplatesApi";
import type { FeatureFlag } from "@/features/admin/featureFlagsApi";
import type { PlatformConfig } from "@/features/platform/api";
import type { SubscriptionPlan } from "@/features/billing/api";
import {
    buildConfigDraft,
    buildFlagDrafts,
    buildPlanDrafts,
    buildTemplateDrafts,
    reconcileConfigDraft,
    reconcileRecordDrafts,
} from "./platformAdminModel";
import {
    EMPTY_NEW_FLAG,
    EMPTY_NEW_PLAN,
    EMPTY_NEW_TEMPLATE,
    usePlatformAdminMutations,
} from "./usePlatformAdminMutations";

export function usePlatformAdminContent(
    config: PlatformConfig,
    plans: SubscriptionPlan[],
    flags: FeatureFlag[],
    templates: EmailTemplate[],
) {
    const [configDraft, setConfigDraft] = useState(() => buildConfigDraft(config));
    const [planDrafts, setPlanDrafts] = useState(() => buildPlanDrafts(plans));
    const [flagDrafts, setFlagDrafts] = useState(() => buildFlagDrafts(flags));
    const [templateDrafts, setTemplateDrafts] = useState(() => buildTemplateDrafts(templates));
    const [newPlan, setNewPlan] = useState(EMPTY_NEW_PLAN);
    const [newFlag, setNewFlag] = useState(EMPTY_NEW_FLAG);
    const [newTemplate, setNewTemplate] = useState(EMPTY_NEW_TEMPLATE);
    const mutations = usePlatformAdminMutations({ setNewPlan, setNewFlag, setNewTemplate });

    // Reconcile incoming server data during render, preserving user edits.
    const [prevConfig, setPrevConfig] = useState(config);
    if (config !== prevConfig) {
        setPrevConfig(config);
        setConfigDraft((current) =>
            reconcileConfigDraft(current, buildConfigDraft(prevConfig), buildConfigDraft(config)),
        );
    }
    const [prevPlans, setPrevPlans] = useState(plans);
    if (plans !== prevPlans) {
        setPrevPlans(plans);
        setPlanDrafts((current) => reconcileRecordDrafts(current, buildPlanDrafts(prevPlans), buildPlanDrafts(plans)));
    }
    const [prevFlags, setPrevFlags] = useState(flags);
    if (flags !== prevFlags) {
        setPrevFlags(flags);
        setFlagDrafts((current) => reconcileRecordDrafts(current, buildFlagDrafts(prevFlags), buildFlagDrafts(flags)));
    }
    const [prevTemplates, setPrevTemplates] = useState(templates);
    if (templates !== prevTemplates) {
        setPrevTemplates(templates);
        setTemplateDrafts((current) =>
            reconcileRecordDrafts(current, buildTemplateDrafts(prevTemplates), buildTemplateDrafts(templates)),
        );
    }

    return {
        configDraft,
        setConfigDraft,
        planDrafts,
        setPlanDrafts,
        flagDrafts,
        setFlagDrafts,
        templateDrafts,
        setTemplateDrafts,
        newPlan,
        setNewPlan,
        newFlag,
        setNewFlag,
        newTemplate,
        setNewTemplate,
        ...mutations,
    };
}

export type PlatformAdminModel = ReturnType<typeof usePlatformAdminContent>;
