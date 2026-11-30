import { Card, CardContent } from "@/components/ui/card";
type Highlight = { value: string; label: string };
type AuthMarketingPanelProps = {
    appName: string;
    eyebrow: string;
    title: string;
    description: string;
    highlights?: Highlight[];
    points?: string[];
};
export function AuthMarketingPanel({
    appName,
    eyebrow,
    title,
    description,
    highlights = [],
    points = [],
}: AuthMarketingPanelProps) {
    return (
        <div className="flex h-full w-full min-w-0 flex-col justify-between">
            <div className="flex w-full min-w-0 flex-col gap-8">
                <header className="flex w-full min-w-0 flex-col gap-4">
                    <p className="font-mono text-xs/4 font-medium uppercase text-muted-foreground">{eyebrow}</p>
                    <h1 className="max-w-xl w-full text-[2rem]/10 tracking-[-1.28px] font-semibold xl:text-5xl/none xl:tracking-[-2.4px]">
                        {title}
                    </h1>
                    <p className="max-w-[560px] w-full text-base/6 text-muted-foreground">{description}</p>
                </header>
                {highlights.length > 0 && (
                    <div className="grid w-full grid-cols-1 gap-4 xl:grid-cols-3">
                        {highlights.map((item) => (
                            <Card key={item.label} size="sm" className="min-w-0 bg-background/60">
                                <CardContent>
                                    <dl>
                                        <dt className="text-xs text-muted-foreground">{item.label}</dt>
                                        <dd className="tabular-nums break-words mt-1">{item.value}</dd>
                                    </dl>
                                </CardContent>
                            </Card>
                        ))}
                    </div>
                )}
                {points.length > 0 && (
                    <ul className="mb-1.5 text-sm/5 tracking-[-0.28px] font-medium">
                        {points.map((point) => (
                            <li key={point} className="flex items-start gap-3 text-sm text-muted-foreground">
                                <span aria-hidden="true" className="mt-1.5 size-2 shrink-0 rounded-full bg-primary" />
                                <span>{point}</span>
                            </li>
                        ))}
                    </ul>
                )}
            </div>
            <footer className="w-full border-t border-border pt-6">
                <p className="text-sm/5 tracking-[-0.28px] font-medium">{appName}</p>
            </footer>
        </div>
    );
}
