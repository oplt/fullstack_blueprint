import { Copy } from "lucide-react";
import { Button } from "@/components/ui/button";
import { notify } from "@/lib/notify";
import { copyTextToClipboard, stringifyPretty } from "./jsonDisplay";

type JsonBlockProps = { data: unknown; showCopy?: boolean; maxHeight?: number };

export function JsonBlock({ data, showCopy = true, maxHeight }: JsonBlockProps) {
    const text = stringifyPretty(data);
    return (
        <div className="space-y-2">
            {showCopy ? (
                <Button
                    variant="outline"
                    onClick={() =>
                        void copyTextToClipboard(text).then((ok) =>
                            notify({
                                message: ok ? "JSON copied." : "Could not copy JSON.",
                                severity: ok ? "success" : "warning",
                            }),
                        )
                    }
                    type="button"
                >
                    <Copy />
                    Copy JSON
                </Button>
            ) : null}
            <pre
                className="m-0 overflow-auto rounded-lg border border-border bg-muted/30 p-4 font-mono text-sm/5 text-foreground"
                style={maxHeight === undefined ? undefined : { maxHeight }}
            >
                {text}
            </pre>
        </div>
    );
}
