import { useQuery } from "@tanstack/react-query";

import { getPlatformMetadata } from "./api";
import { queryKeys } from "@/lib/queryKeys";
import { QUERY_STALE_TIMES } from "@/lib/queryTiming";

export function usePlatformMetadata() {
    return useQuery({
        queryKey: queryKeys.platform.metadata,
        // Deployment-public metadata is shared across identities and consumers;
        // keep the pending request so concurrent remounts reuse a single fetch.
        queryFn: () => getPlatformMetadata(),
        staleTime: QUERY_STALE_TIMES.platformMetadata,
        retryOnMount: false,
        refetchOnWindowFocus: false,
    });
}
