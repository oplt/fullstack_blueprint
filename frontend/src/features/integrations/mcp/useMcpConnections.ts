import { useCallback } from "react";
import { useQueryClient } from "@tanstack/react-query";

export function useMcpRefresh(owner: string) {
    const client = useQueryClient();
    return useCallback(async () => {
        await client.invalidateQueries({ queryKey: ["mcp", owner] });
        // The same scoped keys are used by the chatbot and integration screens.
    }, [client, owner]);
}
