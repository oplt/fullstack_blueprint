import { useState } from "react";
import { ChevronDown, LockKeyhole } from "lucide-react";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Stack } from "../../components/PageLayout";
import { MfaQrCode } from "./MfaQrCode";
import type { ProfileModel } from "./useProfileView";

type MfaSetup = NonNullable<ProfileModel["enableMfaMutation"]["data"]>;

function MfaStatus({ enabled }: { enabled: boolean }) {
    return (
        <div className="flex min-w-0 items-start gap-2">
            <LockKeyhole aria-hidden="true" className="mt-0.5 shrink-0" />
            <p className="min-w-0 break-words">
                {enabled ? "MFA is active on this account." : "Add an authenticator to protect your account."}
            </p>
        </div>
    );
}

function MfaSetupContent({ m, setup }: { m: ProfileModel; setup: MfaSetup }) {
    return (
        <Stack gap="sm" className="pt-2">
            <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                Scan the QR code, then confirm with a 6-digit code.
            </div>
            <MfaQrCode provisioningUri={setup.provisioning_uri} />
            <span className="break-all text-sm/5">Secret: {setup.secret}</span>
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
        </Stack>
    );
}

function MfaSetup({ m }: { m: ProfileModel }) {
    const setup = m.enableMfaMutation.data;
    const [expanded, setExpanded] = useState(false);
    const isExpanded = Boolean(setup) && expanded;
    const toggleSetup = () => {
        if (setup) {
            setExpanded((value) => !value);
            return;
        }
        m.enableMfaMutation.mutate(undefined, { onSuccess: () => setExpanded(true) });
    };
    return (
        <>
            <Button
                variant="outline"
                onClick={toggleSetup}
                disabled={m.enableMfaMutation.isPending}
                aria-expanded={setup ? isExpanded : undefined}
                type="button"
            >
                {m.enableMfaMutation.isPending
                    ? "Starting MFA setup"
                    : isExpanded
                      ? "Hide MFA setup"
                      : "Start MFA setup"}
                <ChevronDown
                    aria-hidden="true"
                    className={isExpanded ? "rotate-180 transition-transform" : "transition-transform"}
                />
            </Button>
            {setup && isExpanded && <MfaSetupContent m={m} setup={setup} />}
        </>
    );
}

function MfaDisableForm({ m }: { m: ProfileModel }) {
    return (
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
    );
}

export function MfaPanel({ m }: { m: ProfileModel }) {
    const user = m.userQuery.data;
    return (
        <div className="flex min-w-0 flex-col gap-3">
            <div className="min-w-0">
                <h3 className="text-sm/5 font-medium">Multi-factor authentication</h3>
                <p className="text-sm/5 text-muted-foreground">
                    Use a TOTP authenticator app to protect high-privilege access and sensitive account actions.
                </p>
            </div>
            <Stack gap="sm">
                <MfaStatus enabled={user?.mfa_enabled ?? false} />
                {user?.mfa_enabled ? <MfaDisableForm m={m} /> : <MfaSetup m={m} />}
            </Stack>
        </div>
    );
}
