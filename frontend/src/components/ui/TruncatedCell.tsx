import { Tooltip, TooltipContent, TooltipTrigger } from "./tooltip";
type TruncatedCellProps = {
    children: string | number | null | undefined;
    maxChars?: number;
    emptyLabel?: string;
    variant?: string;
    component?: keyof HTMLElementTagNameMap;
};
export function TruncatedCell({
    children,
    maxChars = 48,
    emptyLabel = "—",
    component: Component = "span",
}: TruncatedCellProps) {
    if (children == null || children === "")
        return <Component className="text-sm text-muted-foreground">{emptyLabel}</Component>;
    const full = String(children);
    if (full.length <= maxChars) return <Component className="block max-w-full truncate text-sm/5">{full}</Component>;
    const preview = full.slice(0, Math.max(1, maxChars - 1)) + "…";
    return (
        <Tooltip>
            <TooltipTrigger render={<Component className="block max-w-full truncate text-sm/5 cursor-help" />}>
                {preview}
            </TooltipTrigger>
            <TooltipContent>{full}</TooltipContent>
        </Tooltip>
    );
}
