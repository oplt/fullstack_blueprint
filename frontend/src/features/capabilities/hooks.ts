import { useQuery } from "@tanstack/react-query";
import { queryKeys } from "@/lib/queryKeys";
import { getCapabilityAvailability } from "./api";

export function useCapabilityAvailability() {
    return useQuery({
        queryKey: queryKeys.capabilities,
        queryFn: () => getCapabilityAvailability(),
        staleTime: 60_000,
        retryOnMount: false,
        refetchOnWindowFocus: false,
    });
}
