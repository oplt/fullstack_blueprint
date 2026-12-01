import { useRef, type ChangeEvent } from "react";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Trash2, Laptop, Save, Upload } from "lucide-react";
import { Avatar, AvatarFallback, AvatarImage } from "../../components/ui/avatar";
import { EmptyState } from "../../components/Feedback";
import { Stack } from "../../components/PageLayout";
import { QueryBoundary } from "../../components/ui/QueryBoundary";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "../../components/ui/tooltip";
import { SectionCard } from "../../components/Section";
import { formatDate, formatDateTime, getInitials } from "@/lib/formatters";
import { getQueryErrorMessage } from "../../lib/queryErrors";
import { MfaPanel } from "./MfaPanel";
import type { ProfileModel } from "./useProfileView";
function AvatarActions({ m, profile }: { m: ProfileModel; profile: ProfileModel["profileQuery"]["data"] }) {
    const fileInputRef = useRef<HTMLInputElement>(null);
    return (
        <TooltipProvider>
            <div className="flex flex-col sm:flex-row gap-3">
                <Tooltip>
                    <TooltipTrigger
                        render={
                            <Button
                                variant="default"
                                size="icon"
                                disabled={m.uploadAvatarMutation.isPending}
                                onClick={() => fileInputRef.current?.click()}
                                aria-label="Upload avatar"
                                type="button"
                            />
                        }
                    >
                        <Upload />
                    </TooltipTrigger>
                    <TooltipContent>Upload JPG, PNG, GIF, or WebP up to 5 MB.</TooltipContent>
                </Tooltip>
                <input
                    ref={fileInputRef}
                    hidden
                    accept="image/*"
                    type="file"
                    onChange={(e: ChangeEvent<HTMLInputElement>) => {
                        const file = e.target.files?.[0];
                        if (file) m.uploadAvatarMutation.mutate(file);
                        e.currentTarget.value = "";
                    }}
                />
                <Tooltip>
                    <TooltipTrigger
                        render={
                            <Button
                                variant="outline"
                                size="icon"
                                disabled={!profile?.avatar_url || m.deleteAvatarMutation.isPending}
                                onClick={() => m.deleteAvatarMutation.mutate()}
                                aria-label="Remove avatar"
                                type="button"
                            />
                        }
                    >
                        <Trash2 />
                    </TooltipTrigger>
                    <TooltipContent>Remove avatar</TooltipContent>
                </Tooltip>
            </div>
        </TooltipProvider>
    );
}

function FullNameForm({ m }: { m: ProfileModel }) {
    const f = m.accountForm;
    return (
        <form onSubmit={f.handleSubmit((v) => m.accountMutation.mutate(v))} className="flex flex-col gap-2">
            <div className="flex min-w-0 items-end gap-2">
                <div className="min-w-0 flex-1">
                    <FormField
                        label="Full name"
                        {...f.register("full_name")}
                        error={!!f.formState.errors.full_name}
                        description={f.formState.errors.full_name?.message}
                    />
                </div>
                <Button
                    type="submit"
                    size="icon"
                    variant="default"
                    aria-label="Save full name"
                    title="Save full name"
                    disabled={m.accountMutation.isPending}
                >
                    <Save />
                </Button>
            </div>
            {m.accountMutation.isSuccess && (
                <p role="alert" className="text-sm/5 text-muted-foreground">
                    Full name updated.
                </p>
            )}
            {m.accountMutation.isError && (
                <p role="alert" className="text-sm/5 text-muted-foreground">
                    {getQueryErrorMessage(m.accountMutation.error, "Failed to update full name.")}
                </p>
            )}
        </form>
    );
}

export function ProfileSummary({ m }: { m: ProfileModel }) {
    const user = m.userQuery.data;
    const profile = m.profileQuery.data;
    return (
        <SectionCard>
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
                <Stack gap="sm">
                    <div className="flex min-w-0 flex-col items-start gap-4 sm:flex-row sm:items-center">
                        <Avatar className="h-[88px] w-[88px] text-2xl/8 tracking-[-0.48px] font-semibold">
                            <AvatarImage src={profile?.avatar_url ?? undefined} alt="" />
                            <AvatarFallback>{getInitials(user?.full_name, user?.email)}</AvatarFallback>
                        </Avatar>
                        <div className="flex min-w-0 flex-col gap-2">
                            <div className="min-w-0">
                                <h5 className="break-words">{user?.full_name ?? "Your profile"}</h5>
                                <span className="break-all text-muted-foreground">{user?.email}</span>
                            </div>
                            <AvatarActions m={m} profile={profile} />
                        </div>
                    </div>
                    <FullNameForm m={m} />
                </Stack>
                <PasswordForm m={m} />
                <MfaPanel m={m} />
            </div>
        </SectionCard>
    );
}
export function SessionsSection({ m }: { m: ProfileModel }) {
    const q = m.sessionsQuery;
    return (
        <SectionCard title="Active sessions" description="Review and revoke sessions you no longer trust.">
            <QueryBoundary
                isLoading={q.isLoading}
                isError={q.isError}
                error={q.error}
                errorFallback="Failed to load active sessions."
                onRetry={() => void q.refetch()}
                isEmpty={!q.data?.length}
                emptyFallback={
                    <EmptyState
                        icon={<Laptop />}
                        title="No active sessions"
                        description="Your signed-in sessions will appear here when available."
                    />
                }
            >
                <div className="flex flex-col gap-2">
                    {q.data?.map((s, i) => (
                        <div
                            key={s.id}
                            className="flex min-w-0 flex-col gap-2 rounded-md border border-border bg-card p-4 text-sm text-card-foreground"
                        >
                            <div className="flex min-w-0 flex-wrap items-start justify-between gap-3">
                                <div className="min-w-0">
                                    <p>Session {i + 1}</p>
                                    <p>Started {formatDateTime(s.created_at)}</p>
                                    <span>Expires {formatDate(s.expires_at)}</span>
                                </div>
                                <Button
                                    variant="outline"
                                    onClick={() => m.revokeSessionMutation.mutate(s.id)}
                                    type="button"
                                >
                                    Revoke
                                </Button>
                            </div>
                        </div>
                    ))}
                </div>
            </QueryBoundary>
        </SectionCard>
    );
}
const passwordFields = [
    { name: "current_password", placeholder: "Current password" },
    { name: "new_password", placeholder: "New password" },
    { name: "confirm_password", placeholder: "Confirm password" },
] as const;

function PasswordForm({ m }: { m: ProfileModel }) {
    const f = m.passwordForm;
    return (
        <div className="flex min-w-0 flex-col gap-2">

            <form
                onSubmit={f.handleSubmit((v) =>
                    m.passwordMutation.mutate({ current_password: v.current_password, new_password: v.new_password }),
                )}
                className="flex flex-col gap-2"
            >
                {passwordFields.map(({ name, placeholder }) => (
                    <FormField
                        key={name}
                        aria-label={placeholder}
                        placeholder={placeholder}
                        type="password"
                        {...f.register(name)}
                        error={!!f.formState.errors[name]}
                        description={f.formState.errors[name]?.message}
                    />
                ))}
                {m.passwordMutation.isSuccess && (
                    <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                        Password updated.
                    </div>
                )}
                {m.passwordMutation.isError && (
                    <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                        {getQueryErrorMessage(m.passwordMutation.error, "Failed to update password.")}
                    </div>
                )}
                <Button type="submit" variant="default" disabled={m.passwordMutation.isPending}>
                    {m.passwordMutation.isPending ? "Updating..." : "Update password"}
                </Button>
            </form>
        </div>
    );
}
