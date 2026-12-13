import { Search, Users } from "lucide-react";
import { ADMIN_USERS_PAGE_SIZE, useAdminUsers } from "./useAdminUsers";
import { useIsMobile } from "../../lib/use-mobile";
import { AdministrationTabs } from "../../app/AdministrationTabs";
import { EmptyState } from "../../components/Feedback";
import { Input } from "../../components/ui/input";
import { PageHeader, PageShell, PageToolbar } from "../../components/PageLayout";
import { PaginationControls } from "../../components/ui/pagination";
import { QueryBoundary } from "../../components/ui/QueryBoundary";
import { SectionCard } from "../../components/Section";
import { Badge } from "../../components/ui/badge";
import { AdminUsersDirectory } from "./AdminUsersDirectory";
import { useAuth } from "../identity/useAuth";

export default function AdminUsersPage() {
    const isMobile = useIsMobile();
    const { currentUser } = useAuth();
    const { search, setSearch, page, setPage, users, usersQuery, statusMutation, activeCount, verifiedCount } =
        useAdminUsers();
    const { data, isLoading, isError, error, refetch } = usersQuery;

    return (
        <PageShell width="wide">
            <AdministrationTabs />
            <PageHeader
                title="Users"
                description="Review workspace accounts, roles, verification, and access status."
            />
            <PageToolbar>
                <div className="relative">
                    <Search
                        aria-hidden="true"
                        className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground"
                    />
                    <Input
                        className="pl-9"
                        placeholder="Search users..."
                        value={search}
                        onChange={(event) => {
                            setSearch(event.target.value);
                            setPage(0);
                        }}
                    />
                </div>
            </PageToolbar>

            <SectionCard
                title="User directory"
                description="Review roles, verification, and status changes from one place."
                action={
                    <div className="flex flex-wrap items-center gap-2">
                        <Badge variant="outline">Total users: {isLoading ? "—" : (data?.total ?? 0)}</Badge>
                        <Badge variant="success">Active on page: {isLoading ? "—" : activeCount}</Badge>
                        <Badge variant="secondary">Verified on page: {isLoading ? "—" : verifiedCount}</Badge>
                    </div>
                }
            >
                <QueryBoundary
                    isLoading={isLoading}
                    isError={isError}
                    error={error}
                    errorFallback="Failed to load users."
                    onRetry={() => void refetch()}
                    loadingFallback={<div className="h-48 animate-pulse rounded-md bg-muted" />}
                    isEmpty={users.length === 0}
                    emptyFallback={
                        <EmptyState
                            icon={<Users />}
                            title="No users found"
                            description="Try broadening the search or check if the current filters are too narrow."
                        />
                    }
                >
                    <AdminUsersDirectory
                        users={users}
                        isMobile={isMobile}
                        isUpdating={statusMutation.isPending}
                        currentUserId={currentUser?.id}
                        onStatusChange={(id, is_active) => statusMutation.mutate({ id, is_active })}
                    />
                </QueryBoundary>
                <PaginationControls
                    count={data?.total ?? 0}
                    page={page}
                    rowsPerPage={ADMIN_USERS_PAGE_SIZE}
                    onPageChange={setPage}
                />
            </SectionCard>
        </PageShell>
    );
}
