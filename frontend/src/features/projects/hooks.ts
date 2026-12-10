import { useQuery } from "@tanstack/react-query";
import { listProjects } from "./api";
import { capabilityAvailability, serverStateFromCapabilityAvailability } from "@/lib/capabilities";
import { useApplicationConfiguration } from "@/app/configuration";
import { queryKeys } from "@/lib/queryKeys";
import { useCapabilityAvailability } from "@/features/capabilities/hooks";

export function useProjectsQuery() {
    const configuration = useApplicationConfiguration();
    const { data: availability } = useCapabilityAvailability();
    const enabled = capabilityAvailability(
        "projects",
        configuration,
        serverStateFromCapabilityAvailability(availability),
    ).available;
    const query = useQuery({
        queryKey: queryKeys.projects.all,
        queryFn: ({ signal }) => listProjects({ signal }),
        enabled,
    });
    return { enabled, query };
}
