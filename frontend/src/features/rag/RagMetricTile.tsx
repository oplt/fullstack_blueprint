import { HelpTooltip } from "../../components/ui/HelpTooltip";
import { Card, CardContent } from "../../components/ui/card";
type RagMetricTileProps = { label: string; value: string | number; helpTermId?: string; description?: string };
export function RagMetricTile({ label, value, helpTermId, description }: RagMetricTileProps) {
    return (
        <Card size="sm" variant="subtle" className="h-full">
            <CardContent>
                <dl>
                    <dt className="ds-muted-caption">
                        {helpTermId ? (
                            <HelpTooltip termId={helpTermId} variant="label">
                                {label}
                            </HelpTooltip>
                        ) : (
                            label
                        )}
                    </dt>
                    <dd className="ui-metric-value">{value}</dd>
                </dl>
                {description && <p className="ds-muted-caption">{description}</p>}
            </CardContent>
        </Card>
    );
}
