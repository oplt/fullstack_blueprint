import { Fragment, useMemo, type ReactNode } from "react";

/** Safe, dependency-free Markdown subset for trusted display text (no raw HTML). */

function safeLink(url: string): string | undefined {
    try {
        const parsed = new URL(url, window.location.origin);
        return ["http:", "https:"].includes(parsed.protocol) ? parsed.href : undefined;
    } catch {
        return undefined;
    }
}

function renderInline(text: string, keyPrefix: string): ReactNode[] {
    const nodes: ReactNode[] = [];
    const pattern = /(`[^`]+`)|(\*\*[^*]+\*\*)|(\*[^*]+\*)|(\[[^\]]+\]\([^)]+\))/g;
    let lastIndex = 0;
    let match: RegExpExecArray | null;
    let key = 0;
    while ((match = pattern.exec(text)) !== null) {
        if (match.index > lastIndex) nodes.push(text.slice(lastIndex, match.index));
        const token = match[0];
        if (token.startsWith("`")) {
            nodes.push(
                <code key={`${keyPrefix}-${key++}`} className="rounded-sm bg-muted px-1 py-0.5 font-mono text-xs/4">
                    {token.slice(1, -1)}
                </code>,
            );
        } else if (token.startsWith("**")) {
            nodes.push(<strong key={`${keyPrefix}-${key++}`}>{token.slice(2, -2)}</strong>);
        } else if (token.startsWith("*")) {
            nodes.push(<em key={`${keyPrefix}-${key++}`}>{token.slice(1, -1)}</em>);
        } else {
            const linkMatch = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(token);
            const href = linkMatch ? safeLink(linkMatch[2]) : undefined;
            nodes.push(
                href ? (
                    <a key={`${keyPrefix}-${key++}`} href={href} target="_blank" rel="noreferrer">
                        {linkMatch![1]}
                    </a>
                ) : (
                    token
                ),
            );
        }
        lastIndex = pattern.lastIndex;
    }
    if (lastIndex < text.length) nodes.push(text.slice(lastIndex));
    return nodes;
}

function renderMarkdownBlock(block: string, key: number): ReactNode {
    const heading = /^(#{1,6})\s+(.*)$/.exec(block);
    if (heading) {
        const level = heading[1].length;
        const content = heading[2];
        const className =
            level === 1
                ? "text-[2rem]/10 tracking-[-1.28px] font-semibold"
                : level === 2
                  ? "text-xl/7 tracking-[-0.4px] font-semibold"
                  : "text-base/6 font-semibold";
        const Tag = `h${Math.min(level, 6)}` as "h1" | "h2" | "h3" | "h4" | "h5" | "h6";
        return (
            <Tag key={key} className={className}>
                {content}
            </Tag>
        );
    }
    if (block.startsWith("```")) {
        return (
            <pre
                key={key}
                className="overflow-auto rounded-md border border-border bg-card p-4 font-mono text-foreground text-sm/5"
            >
                {block.replace(/^```\w*\n?/, "").replace(/```$/, "")}
            </pre>
        );
    }
    const lines = block.split("\n");
    const isList = lines.every((line) => /^\s*[-*+]\s+/.test(line));
    const isOrdered = lines.every((line) => /^\s*\d+[.)]\s+/.test(line));
    if (isList || isOrdered) {
        const items = lines.map((line) => line.replace(/^\s*(?:[-*+]|\d+[.)])\s+/, ""));
        const ListTag = isOrdered ? "ol" : "ul";
        return (
            <ListTag key={key} className="list-disc space-y-1 pl-4">
                {items.map((item, index) => (
                    <li key={index}>{renderInline(item, `${key}-${index}`)}</li>
                ))}
            </ListTag>
        );
    }
    if (lines.every((line) => line.startsWith("> "))) {
        const text = lines.map((line) => line.slice(2)).join(" ");
        return (
            <blockquote key={key} className="border-l-2 border-border pl-3 text-muted-foreground">
                {renderInline(text, `${key}-q`)}
            </blockquote>
        );
    }
    return (
        <p key={key}>
            {lines.map((line, index) => (
                <Fragment key={index}>
                    {renderInline(line, `${key}-${index}`)}
                    {index < lines.length - 1 ? <br /> : null}
                </Fragment>
            ))}
        </p>
    );
}

export function MarkdownRenderer({ content, className }: { content: string; className?: string }) {
    const blocks = useMemo(() => {
        const result: string[] = [];
        let current = "";
        let inFence = false;
        for (const line of content.split("\n")) {
            if (line.startsWith("```")) {
                if (inFence) {
                    current += `\n${line}`;
                    result.push(current);
                    current = "";
                    inFence = false;
                } else {
                    if (current.trim()) result.push(current);
                    current = line;
                    inFence = true;
                }
            } else if (inFence || line.trim()) {
                current += `${current ? "\n" : ""}${line}`;
            } else if (current.trim()) {
                result.push(current);
                current = "";
            }
        }
        if (current.trim()) result.push(current);
        return result;
    }, [content]);
    return (
        <div className={className ?? "space-y-3 text-sm/5"}>
            {blocks.map((block, index) => renderMarkdownBlock(block, index))}
        </div>
    );
}
