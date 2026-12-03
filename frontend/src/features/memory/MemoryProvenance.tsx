import type { MemoryItem } from "./api";

function text(value: unknown): string {
    return typeof value === "string" ? value.slice(0, 2000) : "";
}

function evidenceQuotes(value: unknown): string[] {
    if (!Array.isArray(value)) return [];
    return value.slice(0, 8).flatMap((entry: unknown) => {
        if (!entry || typeof entry !== "object" || !("quote" in entry)) return [];
        const quote = text(entry.quote);
        return quote ? [quote] : [];
    });
}

export function MemoryProvenance({ item }: { item: MemoryItem }) {
    const provenance = item.metadata.provenance ?? {};
    const verification = text(provenance.verification) || "unverified";
    const provider = text(provenance.extraction_provider);
    const model = text(provenance.extraction_model);
    const rationale = text(provenance.confidence_rationale);
    const quotes = evidenceQuotes(provenance.evidence);
    return (
        <div className="flex flex-col gap-1.5 text-sm/5">
            <h3 className="font-medium">Provenance</h3>
            <p className="break-words text-muted-foreground">Verification: {verification}</p>
            {provider && (
                <p className="break-words text-muted-foreground">
                    Extraction: {provider} {model}
                </p>
            )}
            {rationale && <p className="break-words text-muted-foreground">Confidence rationale: {rationale}</p>}
            {quotes.map((quote, index) => (
                <blockquote key={index} className="whitespace-pre-wrap break-words border-s-2 border-border ps-3">
                    {quote}
                </blockquote>
            ))}
        </div>
    );
}
