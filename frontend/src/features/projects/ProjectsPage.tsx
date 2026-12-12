import { notify } from "../../lib/notify";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Card, CardContent } from "@/components/ui/card";
import { FormField } from "@/components/ui/form-field";
import { Skeleton } from "@/components/ui/skeleton";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { useMutation, useQuery, useQueryClient, type UseMutationResult } from "@tanstack/react-query";
import { Plus, CirclePlus, FolderOpen, ArrowRight } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { projectPath } from "@/lib/routePaths";
import { createProject, listProjects, type Project } from "@/features/projects/api";
import { queryKeys } from "../../lib/queryKeys";
import { QUERY_STALE_TIMES } from "../../lib/queryTiming";
import { EmptyState } from "../../components/Feedback";
import { PageHeader, PageShell, PageToolbar } from "../../components/PageLayout";
import { QueryBoundary } from "../../components/ui/QueryBoundary";
import { SectionCard } from "../../components/Section";
import { ResponsiveDrawer } from "../../components/ui/responsive-drawer";
import { PaginationControls } from "../../components/ui/pagination";
import { formatDate } from "@/lib/formatters";

const projectSchema = z.object({
    name: z.string().min(2, "Name must be at least 2 characters").max(255),
    description: z.string().optional(),
});

type ProjectValues = z.infer<typeof projectSchema>;

type CreateFormProps = {
    coreDomainSingular: string;
    register: ReturnType<typeof useForm<ProjectValues>>["register"];
    handleSubmit: ReturnType<typeof useForm<ProjectValues>>["handleSubmit"];
    errors: ReturnType<typeof useForm<ProjectValues>>["formState"]["errors"];
    mutation: UseMutationResult<Project, Error, ProjectValues>;
};

function CreateProjectForm({ coreDomainSingular, register, handleSubmit, errors, mutation }: CreateFormProps) {
    return (
        <form onSubmit={handleSubmit((values) => mutation.mutate(values))} className="flex flex-col gap-4">
            <FormField
                label={`${coreDomainSingular} name`}
                placeholder={`Acme ${coreDomainSingular}`}
                {...register("name")}
                error={!!errors.name}
                description={errors.name?.message}
            />
            <FormField
                label="Description"
                placeholder={`What is this ${coreDomainSingular.toLowerCase()} for?`}
                {...register("description")}
                error={!!errors.description}
                description={errors.description?.message}
                as="textarea"
                rows={4}
            />
            {mutation.isError && (
                <Alert variant="destructive">
                    <AlertDescription>
                        {mutation.error instanceof Error
                            ? mutation.error.message
                            : `Failed to create ${coreDomainSingular.toLowerCase()}.`}
                    </AlertDescription>
                </Alert>
            )}
            <Button type="submit" variant="default" disabled={mutation.isPending}>
                <CirclePlus />
                {mutation.isPending ? "Creating..." : `Create ${coreDomainSingular}`}
            </Button>
        </form>
    );
}

export default function ProjectsPage() {
    const navigate = useNavigate();
    const queryClient = useQueryClient();
    const [createDrawerOpen, setCreateDrawerOpen] = useState(false);
    const [page, setPage] = useState(0);
    const {
        data: projectsPage,
        isLoading,
        isError,
        error,
        refetch,
    } = useQuery({
        queryKey: [...queryKeys.projects.all, "page", page],
        queryFn: ({ signal }) => listProjects({ signal }, { limit: 50, offset: page * 50 }),
        staleTime: QUERY_STALE_TIMES.projects,
    });
    const projects = projectsPage?.items ?? [];
    const form = useForm<ProjectValues>({ resolver: zodResolver(projectSchema) });
    const {
        register,
        handleSubmit,
        reset,
        formState: { errors, isDirty },
    } = form;

    const mutation = useMutation({
        mutationFn: (values: ProjectValues) => createProject(values),
        onSuccess: async (project) => {
            await queryClient.invalidateQueries({ queryKey: queryKeys.projects.all });
            reset();
            setCreateDrawerOpen(false);
            notify({ message: "Project created successfully.", severity: "success" });
            navigate(projectPath(project.id));
        },
    });

    const coreDomainSingular = "Project";
    const coreDomainPlural = "Projects";

    function openCreateDrawer() {
        mutation.reset();
        reset();
        setCreateDrawerOpen(true);
    }

    const createForm = (
        <CreateProjectForm
            coreDomainSingular={coreDomainSingular}
            register={register}
            handleSubmit={handleSubmit}
            errors={errors}
            mutation={mutation}
        />
    );

    return (
        <PageShell width="wide">
            <PageHeader
                title={coreDomainPlural}
                description={`Browse the current ${coreDomainPlural.toLowerCase()} and scan for missing descriptions or naming gaps.`}
            />
            <PageToolbar>
                <Button variant="default" onClick={openCreateDrawer} type="button">
                    <Plus />
                    New {coreDomainSingular.toLowerCase()}
                </Button>
            </PageToolbar>
            <SectionCard title={`Your ${coreDomainPlural}`}>
                <QueryBoundary
                    isLoading={isLoading}
                    isError={isError}
                    error={error}
                    errorFallback={`Failed to load ${coreDomainPlural.toLowerCase()}.`}
                    onRetry={() => void refetch()}
                    loadingFallback={
                        <div className="grid min-w-0 gap-3">
                            {Array.from({ length: 4 }, (_, index) => (
                                <Skeleton key={index} className="h-24 w-full" />
                            ))}
                        </div>
                    }
                    isEmpty={!projects || projects.length === 0}
                    emptyFallback={
                        <EmptyState
                            icon={<FolderOpen />}
                            title={`No ${coreDomainPlural.toLowerCase()} yet`}
                            description={`Create the first ${coreDomainSingular.toLowerCase()} to give the workspace structure and momentum.`}
                            action={
                                <Button variant="default" onClick={openCreateDrawer} type="button">
                                    <Plus />
                                    New {coreDomainSingular.toLowerCase()}
                                </Button>
                            }
                        />
                    }
                >
                    <div className="grid min-w-0 gap-3">
                        {projects?.map((project) => (
                            <Card key={project.id} className="min-w-0">
                                <CardContent className="flex min-w-0 flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                                    <div className="flex min-w-0 items-center gap-3">
                                        <div className="grid size-(--control-height) shrink-0 place-items-center rounded-md bg-primary/10 text-primary">
                                            <FolderOpen aria-hidden="true" />
                                        </div>
                                        <div className="min-w-0">
                                            <p className="break-words font-medium">{project.name}</p>
                                            <span className="text-sm/5 text-muted-foreground">
                                                Created {formatDate(project.created_at)}
                                            </span>
                                        </div>
                                    </div>
                                    <p className="min-w-0 flex-1 break-words text-sm/5 text-muted-foreground">
                                        {project.description ||
                                            `No description yet for this ${coreDomainSingular.toLowerCase()}.`}
                                    </p>
                                    <Button
                                        variant="ghost"
                                        onClick={() => navigate(projectPath(project.id))}
                                        type="button"
                                        className="shrink-0"
                                    >
                                        Open workspace
                                        <ArrowRight />
                                    </Button>
                                </CardContent>
                            </Card>
                        ))}
                    </div>
                </QueryBoundary>
                {projectsPage && projectsPage.total > projectsPage.limit && (
                    <PaginationControls
                        count={projectsPage.total}
                        page={page}
                        rowsPerPage={projectsPage.limit}
                        onPageChange={setPage}
                    />
                )}
            </SectionCard>

            <ResponsiveDrawer
                open={createDrawerOpen}
                onOpenChange={setCreateDrawerOpen}
                title={`Create ${coreDomainSingular}`}
                description={`Start a new ${coreDomainSingular.toLowerCase()} with a clear name and optional context.`}
                dirty={isDirty}
                discardMessage={`You have unsaved ${coreDomainSingular.toLowerCase()} details that will be lost.`}
            >
                {createForm}
            </ResponsiveDrawer>
        </PageShell>
    );
}
