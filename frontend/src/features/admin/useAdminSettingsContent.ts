import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { updateConfigSettings, type ConfigSettingsResponse } from "@/features/admin/settingsApi";
import { queryKeys } from "../../lib/queryKeys";
import { useMutationErrorToast } from "../../lib/useMutationErrorToast";
import { reconcileConfigDrafts } from "./settingsModel";

function configValues(items: ConfigSettingsResponse["items"]) {
    return Object.fromEntries(items.map((item) => [item.key, item.value]));
}

export function useAdminSettingsContent(configData: ConfigSettingsResponse) {
    const queryClient = useQueryClient();
    const toastError = useMutationErrorToast();
    const [configDrafts, setConfigDrafts] = useState<Record<string, string>>(() => configValues(configData.items));
    const [prevConfig, setPrevConfig] = useState(configData);
    if (configData !== prevConfig) {
        setPrevConfig(configData);
        setConfigDrafts((current) =>
            reconcileConfigDrafts(current, configValues(prevConfig.items), configValues(configData.items)),
        );
    }
    const configMutation = useMutation({
        mutationFn: updateConfigSettings,
        onSuccess: (data) => {
            queryClient.setQueryData(queryKeys.settings.config, data);
            setConfigDrafts(configValues(data.items));
        },
        onError: (error) => toastError(error, "Failed to save config."),
    });
    const changedConfigCount = configData.items.filter(
        (item) => (configDrafts[item.key] ?? item.value) !== item.value,
    ).length;
    return {
        changedConfigCount,
        configDrafts,
        setConfigDrafts,
        configMutation,
    };
}

export type AdminSettingsModel = ReturnType<typeof useAdminSettingsContent>;
