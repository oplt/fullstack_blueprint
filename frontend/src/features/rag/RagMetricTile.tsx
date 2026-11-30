import { HelpTooltip } from "../../components/ui/HelpTooltip";
import { Card, CardContent } from "../../components/ui/card";
type RagMetricTileProps = { label: string; value: string | number; helpTermId?: string; description?: string };
export function RagMetricTile({ label, value, helpTermId, description }: RagMetricTileProps) {
    return (
        <Card size="sm" variant="subtle" className="h-full">
            <CardContent>
                <dl>
                    <dt className="text-xs text-muted-foreground">
                        {helpTermId ? (
                            <HelpTooltip termId={helpTermId} variant="label">
                                {label}
                            </HelpTooltip>
                        ) : (
                            label
                        )}
                    </dt>
                    <dd className="tabular-nums break-words">{value}</dd>
                </dl>
                {description && <p className="text-xs text-muted-foreground">{description}</p>}
            </CardContent>
        </Card>
    );
}
