import { useCallback } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { queryKeys } from "@/lib/queryKeys";

export function useMcpRefresh(owner: string) {
    const client = useQueryClient();
    return useCallback(async () => {
        await Promise.all([
            client.invalidateQueries({ queryKey: queryKeys.mcp.connections(owner) }),
            client.invalidateQueries({ queryKey: ["mcp", owner, "activity"] }),
        ]);
    }, [client, owner]);
}
