import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { useEffect, useRef, useState } from "react";
import { Link as RouterLink, useSearchParams } from "react-router-dom";
import { resendVerification, verifyEmail } from "@/features/identity/authApi";
import { AuthMarketingPanel } from "./AuthMarketingPanel";
import { AuthShell } from "./AuthShell";
import { emailSchema } from "./authSchemas";
import { usePlatformMetadata } from "../platform/hooks";
import { getQueryErrorMessage } from "../../lib/queryErrors";
import { useOneTimeAuthToken } from "./useOneTimeAuthToken";

type ResendProps = {
    email: string;
    resendDone: boolean;
    resending: boolean;
    resendError: string;
    onEmailChange: (value: string) => void;
    onResend: () => void;
};

function ResendVerificationForm({ email, resendDone, resending, resendError, onEmailChange, onResend }: ResendProps) {
    return (
        <div className="flex flex-col gap-ui-md">
            <FormField
                label="Email"
                type="email"
                value={email}
                onChange={(event: any) => onEmailChange(event.target.value)}
                error={Boolean(resendError) && !resendDone}
                description={resendError && !resendDone ? resendError : "Use the same address you registered with."}
            />
            {resendDone && (
                <div role="alert" className="rounded-lg border border-border p-ui-sm text-body-md">
                    A new verification email has been sent.
                </div>
            )}
            {!resendDone && (
                <Button variant="default" disabled={resending} onClick={onResend} type="button">
                    {resending ? "Sending..." : "Resend verification email"}
                </Button>
            )}
            <Button variant="ghost" render={<RouterLink to="/" />} type="button">
                Back to sign in
            </Button>
        </div>
    );
}

type VerifyStatusProps = {
    status: "loading" | "success" | "error" | "no-token";
    email: string;
    resendDone: boolean;
    resending: boolean;
    resendError: string;
    onEmailChange: (value: string) => void;
    onResend: () => void;
};

function VerifyStatusContent({
    status,
    email,
    resendDone,
    resending,
    resendError,
    onEmailChange,
    onResend,
}: VerifyStatusProps) {
    if (status === "loading") {
        return (
            <div className="grid place-items-center py-8">
                <span
                    className="inline-block animate-spin rounded-full border-2 border-primary border-t-transparent"
                    role="progressbar"
                />
            </div>
        );
    }
    if (status === "success") {
        return (
            <div className="flex flex-col gap-ui-md">
                <div role="alert" className="rounded-lg border border-border p-ui-sm text-body-md">
                    Your email has been verified. You can now sign in.
                </div>
                <Button variant="default" render={<RouterLink to="/" />} type="button">
                    Go to sign in
                </Button>
            </div>
        );
    }
    return (
        <div className="flex flex-col gap-ui-md">
            {status === "error" && (
                <div role="alert" className="rounded-lg border border-border p-ui-sm text-body-md">
                    The verification link is invalid or has expired.
                </div>
            )}
            {status === "no-token" && (
                <div role="alert" className="rounded-lg border border-border p-ui-sm text-body-md">
                    Check your email for a verification link, or request a new one below.
                </div>
            )}
            <ResendVerificationForm
                email={email}
                resendDone={resendDone}
                resending={resending}
                resendError={resendError}
                onEmailChange={onEmailChange}
                onResend={onResend}
            />
        </div>
    );
}

export default function VerifyEmailPage() {
    const [searchParams] = useSearchParams();
    const token = useOneTimeAuthToken();
    const [email, setEmail] = useState(searchParams.get("email")?.trim() ?? "");
    const [status, setStatus] = useState<"loading" | "success" | "error" | "no-token">(token ? "loading" : "no-token");
    const [resendDone, setResendDone] = useState(false);
    const [resending, setResending] = useState(false);
    const [resendError, setResendError] = useState("");
    const verificationToken = useRef<string | null>(null);
    const { data: platformMetadata } = usePlatformMetadata();
    const appName = platformMetadata?.app_name ?? "Fullstack Blueprint";

    useEffect(() => {
        if (!token) {
            return;
        }
        if (verificationToken.current === token) return;
        verificationToken.current = token;
        verifyEmail({ token })
            .then(() => setStatus("success"))
            .catch(() => setStatus("error"));
    }, [token]);

    async function handleResend() {
        const parsed = emailSchema.safeParse({ email: email.trim() });
        if (!parsed.success) {
            setResendError(parsed.error.issues[0]?.message ?? "Enter a valid email address.");
            return;
        }

        setResending(true);
        setResendError("");
        try {
            await resendVerification({ email: parsed.data.email });
            setResendDone(true);
        } catch (error) {
            setResendError(getQueryErrorMessage(error, "Failed to resend verification email."));
        } finally {
            setResending(false);
        }
    }

    return (
        <AuthShell
            sideContent={
                <AuthMarketingPanel
                    appName={appName}
                    eyebrow="Identity confirmation"
                    title="Verify your email and unlock the full experience."
                    description="The verification flow is clearer now, with direct guidance when links expire and a simpler resend path when users need another attempt."
                    highlights={[
                        { value: "Trust", label: "Better account legitimacy signals" },
                        { value: "Clarity", label: "More obvious next steps" },
                        { value: "Speed", label: "A simpler resend flow" },
                    ]}
                    points={[
                        "Use the original verification link if it is still valid.",
                        "If it expired, request another message without leaving the page.",
                    ]}
                />
            }
        >
            <div className="flex flex-col gap-ui-lg">
                <div>
                    <span className="text-primary">Email verification</span>
                    <h1 className="mt-1">Confirm your email address</h1>
                    <span className="mt-ui-xs text-muted-foreground">
                        Verification improves account trust and unlocks the full sign-in experience.
                    </span>
                </div>

                <VerifyStatusContent
                    status={status}
                    email={email}
                    resendDone={resendDone}
                    resending={resending}
                    resendError={resendError}
                    onEmailChange={(value) => {
                        setEmail(value);
                        setResendError("");
                    }}
                    onResend={handleResend}
                />
            </div>
        </AuthShell>
    );
}
