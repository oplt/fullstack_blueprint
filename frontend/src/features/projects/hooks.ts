import { useQuery } from "@tanstack/react-query";
import { listProjects } from "./api";
import { queryKeys } from "@/lib/queryKeys";

export function useProjectsQuery() {
    const query = useQuery({
        queryKey: queryKeys.projects.all,
        queryFn: ({ signal }) => listProjects({ signal }),
    });
    return { enabled: true, query };
}
