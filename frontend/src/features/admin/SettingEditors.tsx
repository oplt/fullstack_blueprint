import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Badge } from "@/components/ui/badge";
import type { ConfigEntry } from "@/features/admin/settingsApi";

function BooleanSettingButton({ value, onChange }: { value: string; onChange: (value: string) => void }) {
    const enabled = value.toLowerCase() === "true";
    return (
        <Button
            type="button"
            variant={enabled ? "default" : "outline"}
            aria-pressed={enabled}
            onClick={() => onChange(enabled ? "false" : "true")}
        >
            {enabled ? "Enabled" : "Disabled"}
        </Button>
    );
}

export function ConfigEntryEditor({
    item,
    value,
    onChange,
}: {
    item: ConfigEntry;
    value: string;
    onChange: (value: string) => void;
}) {
    return (
        <div className="flex min-w-0 flex-col gap-2 border-b border-border py-3 text-sm text-card-foreground last:border-b-0">
            <div className="flex min-w-0 flex-wrap items-start justify-between gap-2">
                <div className="min-w-0">
                    <p className="break-all font-medium">{item.key}</p>
                    {item.description && <p className="break-words text-muted-foreground">{item.description}</p>}
                </div>
                <div className="flex flex-row flex-wrap gap-2">
                    <Badge variant={item.is_secret ? "warning" : "outline"}>
                        {item.is_secret ? "Secret" : item.value_type}
                    </Badge>
                    {item.is_custom && <Badge variant="secondary">Custom</Badge>}
                    {item.requires_restart && <Badge variant="warning">Restart required</Badge>}
                </div>
            </div>
            {item.key === "REQUIRE_EMAIL_VERIFICATION" ? (
                <BooleanSettingButton value={value} onChange={onChange} />
            ) : (
                <FormField
                    type={item.is_secret ? "password" : "text"}
                    value={value}
                    onChange={(event: any) => onChange(event.target.value)}
                    description={
                        item.is_secret ? "Stored value is masked. Enter a new value to replace it." : undefined
                    }
                />
            )}
        </div>
    );
}
