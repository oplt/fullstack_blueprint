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
