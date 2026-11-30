import type { AuthUser } from "@/features/identity/authApi";
import { Badge } from "../../components/ui/badge";
import { SectionCard } from "../../components/Section";
type Props = { user: AuthUser | null };
function AccountCheck({
    label,
    active,
    activeValue,
    inactiveValue,
    activeDescription,
    inactiveDescription,
}: {
    label: string;
    active: boolean;
    activeValue: string;
    inactiveValue: string;
    activeDescription: string;
    inactiveDescription: string;
}) {
    return (
        <div className="rounded-md border border-border min-w-0 bg-card p-2">
            <div className="flex items-start justify-between gap-2">
                <p className="min-w-0 break-words text-sm/5 tracking-[-0.28px] font-medium">{label}</p>
                <Badge variant={active ? "success" : "warning"}>{active ? activeValue : inactiveValue}</Badge>
            </div>
            <p className="mt-2 text-sm text-muted-foreground">{active ? activeDescription : inactiveDescription}</p>
        </div>
    );
}
export function AccountHealthCard({ user }: Props) {
    return (
        <SectionCard
            title="Account health"
            description="Settings that affect trust and security."
            compact
            contentClassName="flex flex-col"
        >
            <div className="grid min-w-0 grid-cols-1 gap-2">
                <AccountCheck
                    label="Email verification"
                    active={user?.is_verified ?? false}
                    activeValue="Verified"
                    inactiveValue="Action needed"
                    activeDescription="Your sign-in identity is confirmed."
                    inactiveDescription="Verify your email to improve recovery and trust."
                />
                <AccountCheck
                    label="Multi-factor authentication"
                    active={user?.mfa_enabled ?? false}
                    activeValue="Enabled"
                    inactiveValue="Recommended"
                    activeDescription="An extra layer of account protection is active."
                    inactiveDescription="Turn on MFA to reduce account risk."
                />
            </div>
        </SectionCard>
    );
}
