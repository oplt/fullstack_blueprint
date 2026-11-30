import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Badge } from "@/components/ui/badge";
import { FormGrid } from "../../components/ui/FormGrid";
import { Trash2 } from "lucide-react";
import type { ConfigEntry, DatabaseSetting } from "@/features/admin/settingsApi";
import { ActionBar } from "../../components/PageLayout";
import { formatDateTime } from "@/lib/formatters";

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
        <div className="flex min-w-0 flex-col gap-2 rounded-md border border-border bg-card p-4 text-sm text-card-foreground">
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
            <FormField
                type={item.is_secret ? "password" : "text"}
                value={value}
                onChange={(event: any) => onChange(event.target.value)}
                description={item.is_secret ? "Stored value is masked. Enter a new value to replace it." : undefined}
            />
        </div>
    );
}

type DatabaseEditorProps = {
    item: DatabaseSetting;
    draft: { value: string; description: string };
    onDraftChange: (draft: { value: string; description: string }) => void;
    onSave: () => void;
    onDelete: () => void;
    isSaving: boolean;
    isDeleting: boolean;
};

export function DatabaseSettingEditor({
    item,
    draft,
    onDraftChange,
    onSave,
    onDelete,
    isSaving,
    isDeleting,
}: DatabaseEditorProps) {
    return (
        <div className="flex min-w-0 flex-col gap-3 rounded-md border border-border bg-card p-4 text-sm text-card-foreground">
            <div className="flex min-w-0 flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                    <p className="break-all font-medium">{item.key}</p>
                    <span className="text-muted-foreground">Updated {formatDateTime(item.updated_at)}</span>
                </div>
                <Button size="icon" aria-label={`Delete ${item.key}`} onClick={onDelete} disabled={isDeleting}>
                    <Trash2 />
                </Button>
            </div>
            <FormGrid columns="2">
                <FormField
                    label="Value"
                    value={draft.value}
                    onChange={(event: any) => onDraftChange({ ...draft, value: event.target.value })}
                    as="textarea"
                    rows={3}
                />
                <FormField
                    label="Description"
                    value={draft.description}
                    onChange={(event: any) => onDraftChange({ ...draft, description: event.target.value })}
                    as="textarea"
                    rows={3}
                />
            </FormGrid>
            <ActionBar align="start">
                <Button variant="default" disabled={isSaving} onClick={onSave} type="button">
                    {isSaving ? "Saving..." : "Save setting"}
                </Button>
            </ActionBar>
        </div>
    );
}
