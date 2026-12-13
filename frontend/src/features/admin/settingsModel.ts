import type { ConfigEntry } from "./settingsApi";

export function changedConfigEntries(items: Pick<ConfigEntry, "key" | "value">[], drafts: Record<string, string>) {
    return items
        .filter((item) => (drafts[item.key] ?? item.value) !== item.value)
        .map((item) => ({ key: item.key, value: drafts[item.key] ?? item.value }));
}

export function reconcileConfigDrafts(
    current: Record<string, string>,
    oldServer: Record<string, string>,
    newServer: Record<string, string>,
): Record<string, string> {
    const next: Record<string, string> = { ...current };
    for (const [key, value] of Object.entries(newServer)) {
        if (key in oldServer && oldServer[key] !== current[key]) continue;
        next[key] = value;
    }
    return next;
}
