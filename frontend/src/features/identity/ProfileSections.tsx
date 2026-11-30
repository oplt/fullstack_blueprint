import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Trash2, Laptop, LockKeyhole, MapPin, Globe, Upload } from "lucide-react";
import { Avatar, AvatarFallback, AvatarImage } from "../../components/ui/avatar";
import { EmptyState } from "../../components/Feedback";
import { QueryBoundary } from "../../components/ui/QueryBoundary";
import { ResponsiveCardGrid } from "../../components/Section";
import { SectionCard } from "../../components/Section";
import { formatDate, formatDateTime, getInitials } from "@/lib/formatters";
import { getQueryErrorMessage } from "../../lib/queryErrors";
import type { ProfileModel } from "./useProfileView";
import { MfaQrCode } from "./MfaQrCode";
function AvatarActions({ m, profile }: { m: ProfileModel; profile: ProfileModel["profileQuery"]["data"] }) {
    return (
        <div className="flex flex-col sm:flex-row gap-3">
            <Button variant="default" disabled={m.uploadAvatarMutation.isPending} render={<label />} type="button">
                <Upload />
                {m.uploadAvatarMutation.isPending ? "Uploading..." : "Upload avatar"}
                <input
                    hidden
                    accept="image/*"
                    type="file"
                    onChange={(e: any) => {
                        const file = e.target.files?.[0];
                        if (file) m.uploadAvatarMutation.mutate(file);
                        e.currentTarget.value = "";
                    }}
                />
            </Button>
            <Button
                variant="outline"
                disabled={!profile?.avatar_url || m.deleteAvatarMutation.isPending}
                onClick={() => m.deleteAvatarMutation.mutate()}
                type="button"
            >
                <Trash2 />
                Remove avatar
            </Button>
        </div>
    );
}

function LocationWebsiteCards({ profile }: { profile: ProfileModel["profileQuery"]["data"] }) {
    const rows = [
        { icon: <MapPin />, label: "Location", value: profile?.location || "No location set" },
        {
            icon: <Globe />,
            label: "Website",
            value: profile?.website || "No website shared",
            website: profile?.website,
        },
    ];
    return (
        <ResponsiveCardGrid columns={2}>
            {rows.map((row) => (
                <div
                    key={row.label}
                    className="rounded-md border border-border bg-card text-sm text-card-foreground flex min-w-0 flex-col gap-2 py-3 min-w-0 bg-card/80 p-4"
                >
                    <div className="flex flex-row gap-2">
                        {row.icon}
                        <p>{row.label}</p>
                    </div>
                    {row.website ? (
                        <a href={row.website} target="_blank" rel="noreferrer">
                            {row.value}
                        </a>
                    ) : (
                        <p className="text-muted-foreground">{row.value}</p>
                    )}
                </div>
            ))}
        </ResponsiveCardGrid>
    );
}

export function ProfileSummary({ m }: { m: ProfileModel }) {
    const user = m.userQuery.data;
    const profile = m.profileQuery.data;
    return (
        <SectionCard>
            <div className="flex gap-6">
                <div className="flex flex-col sm:flex-row gap-6 items-start sm:items-center">
                    <Avatar className="h-[88px] w-[88px] text-2xl/8 tracking-[-0.48px] font-semibold">
                        <AvatarImage src={profile?.avatar_url ?? undefined} alt="" />
                        <AvatarFallback>{getInitials(user?.full_name, user?.email)}</AvatarFallback>
                    </Avatar>
                    <div>
                        <h5>{user?.full_name ?? "Your profile"}</h5>
                        <span className="text-muted-foreground">{user?.email}</span>
                        <p className="text-muted-foreground">Upload JPG, PNG, GIF, or WebP up to 5 MB.</p>
                    </div>
                </div>
                <AvatarActions m={m} profile={profile} />
                <LocationWebsiteCards profile={profile} />
            </div>
        </SectionCard>
    );
}
export function AccountSection({ m }: { m: ProfileModel }) {
    const f = m.accountForm;
    return (
        <SectionCard title="Account info" description="Update how your name appears across the product.">
            <form onSubmit={f.handleSubmit((v) => m.accountMutation.mutate(v))} className="flex flex-col gap-4">
                <FormField
                    label="Full name"
                    {...f.register("full_name")}
                    error={!!f.formState.errors.full_name}
                    description={f.formState.errors.full_name?.message}
                />
                {m.accountMutation.isSuccess && (
                    <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                        Account details updated.
                    </div>
                )}
                {m.accountMutation.isError && (
                    <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                        {getQueryErrorMessage(m.accountMutation.error, "Failed to update account info.")}
                    </div>
                )}
                <Button type="submit" variant="default" disabled={m.accountMutation.isPending}>
                    Save changes
                </Button>
            </form>
        </SectionCard>
    );
}
export function MfaSection({ m }: { m: ProfileModel }) {
    const user = m.userQuery.data;
    const setup = m.enableMfaMutation.data;
    return (
        <SectionCard
            title="Multi-factor authentication"
            description="Use a TOTP authenticator app to protect high-privilege access and sensitive account actions."
        >
            <div className="flex gap-4">
                <div className="flex flex-row gap-2">
                    <LockKeyhole />
                    <p>
                        {user?.mfa_enabled
                            ? "MFA is active on this account."
                            : "Add an authenticator to protect your account."}
                    </p>
                </div>
                {!user?.mfa_enabled ? (
                    <>
                        <Button
                            variant="outline"
                            onClick={() => m.enableMfaMutation.mutate()}
                            disabled={m.enableMfaMutation.isPending}
                            type="button"
                        >
                            Start MFA setup
                        </Button>
                        {setup && (
                            <div className="flex gap-3">
                                <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                                    Scan QR code, then confirm with a 6-digit code.
                                </div>
                                <MfaQrCode provisioningUri={setup.provisioning_uri} />
                                <span>Secret: {setup.secret}</span>
                                <form
                                    className="flex flex-col gap-4"
                                    onSubmit={m.mfaVerifyForm.handleSubmit((v) => m.verifyMfaMutation.mutate(v))}
                                >
                                    <FormField
                                        label="Authenticator code"
                                        {...m.mfaVerifyForm.register("code")}
                                        error={!!m.mfaVerifyForm.formState.errors.code}
                                        description={m.mfaVerifyForm.formState.errors.code?.message}
                                    />
                                    <Button type="submit">Enable MFA</Button>
                                </form>
                            </div>
                        )}
                    </>
                ) : (
                    <form
                        onSubmit={m.mfaDisableForm.handleSubmit((v) => m.disableMfaMutation.mutate(v))}
                        className="flex flex-col gap-4"
                    >
                        <FormField
                            label="Authenticator code"
                            {...m.mfaDisableForm.register("code")}
                            error={!!m.mfaDisableForm.formState.errors.code}
                            description={m.mfaDisableForm.formState.errors.code?.message}
                        />
                        <Button type="submit" variant="outline">
                            Disable MFA
                        </Button>
                    </form>
                )}
            </div>
        </SectionCard>
    );
}
export function PublicProfileSection({ m }: { m: ProfileModel }) {
    const f = m.profileForm;
    return (
        <SectionCard title="Public profile" description="Control the profile details other users can discover.">
            <form
                onSubmit={f.handleSubmit((v) =>
                    m.profileMutation.mutate({
                        bio: v.bio || null,
                        location: v.location || null,
                        website: v.website || null,
                    }),
                )}
                className="flex flex-col gap-4"
            >
                {(["bio", "location", "website"] as const).map((name) => (
                    <FormField
                        key={name}
                        label={name[0].toUpperCase() + name.slice(1)}
                        {...f.register(name)}
                        error={!!f.formState.errors[name]}
                        description={f.formState.errors[name]?.message}
                        as={name === "bio" ? "textarea" : "input"}
                        rows={name === "bio" ? 5 : undefined}
                    />
                ))}
                {m.profileMutation.isSuccess && (
                    <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                        Public profile updated.
                    </div>
                )}
                {m.profileMutation.isError && (
                    <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                        {getQueryErrorMessage(m.profileMutation.error, "Failed to update public profile.")}
                    </div>
                )}
                <Button type="submit" variant="default" disabled={m.profileMutation.isPending}>
                    {m.profileMutation.isPending ? "Saving..." : "Save public profile"}
                </Button>
            </form>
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
                <div className="flex gap-3">
                    {q.data?.map((s, i) => (
                        <div
                            key={s.id}
                            className="rounded-md border border-border bg-card text-sm text-card-foreground flex min-w-0 flex-col gap-2 py-3 min-w-0 p-4"
                        >
                            <div className="flex flex-row justify-between">
                                <div>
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
export function PasswordSection({ m }: { m: ProfileModel }) {
    const f = m.passwordForm;
    return (
        <SectionCard title="Change password" description="Refresh your credentials to keep account access secure.">
            <form
                onSubmit={f.handleSubmit((v) =>
                    m.passwordMutation.mutate({ current_password: v.current_password, new_password: v.new_password }),
                )}
                className="flex flex-col gap-4"
            >
                {(["current_password", "new_password", "confirm_password"] as const).map((name) => (
                    <FormField
                        key={name}
                        label={name.replaceAll("_", " ")}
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
        </SectionCard>
    );
}
