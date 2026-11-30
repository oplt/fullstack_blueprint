import { helpTermIdForKey } from "@/lib/helpText";
import { cn } from "@/lib/utils";
import { HelpTooltip } from "@/components/ui/HelpTooltip";
import type { KeyValueItem } from "./keyValueItems";

type KeyValueListProps = {
    items: KeyValueItem[];
    dense?: boolean;
    emptyLabel?: string;
    showHelp?: boolean;
    className?: string;
};

export function KeyValueList({
    items,
    dense = false,
    emptyLabel = "No metrics available.",
    showHelp = true,
    className,
}: KeyValueListProps) {
    if (!items.length) return <p className={cn("text-sm text-muted-foreground", className)}>{emptyLabel}</p>;
    return (
        <dl data-dense={dense} className={cn("m-0 grid min-w-0 grid-cols-1 gap-x-3 gap-y-1", className)}>
            {items.map((item) => {
                const termId = item.helpTermId ?? (showHelp ? helpTermIdForKey(item.key) : null);
                return (
                    <div key={item.key} className="contents">
                        <dt className="border-b border-border py-1 text-sm text-muted-foreground sm:pr-2">
                            {termId ? (
                                <HelpTooltip termId={termId} variant="label">
                                    {item.label}
                                </HelpTooltip>
                            ) : (
                                item.label
                            )}
                        </dt>
                        <dd className="border-b border-border py-1 m-0 min-w-0">
                            <div className="break-words text-sm/5 tracking-[-0.28px] font-medium tabular-nums">
                                {item.value}
                            </div>
                            {item.description ? (
                                <div className="text-xs text-muted-foreground">{item.description}</div>
                            ) : null}
                        </dd>
                    </div>
                );
            })}
        </dl>
    );
}
