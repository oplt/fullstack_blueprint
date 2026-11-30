import { Button } from "@/components/ui/button";
import { AdvancedSettings } from "../../components/ui/AdvancedSettings";
import { JsonBlock } from "../../components/JsonBlock";
import { KeyValueList } from "../../components/KeyValueList";
import { RunStatusBadge } from "../../components/RunStatus";
import { SectionCard } from "../../components/Section";
import { Stack } from "../../components/PageLayout";
import { recordToKeyValueItems } from "../../components/jsonDisplay";
import type { useAgentWorkspace } from "./useAgentWorkspace";
import { Badge } from "@/components/ui/badge";

type Workspace = ReturnType<typeof useAgentWorkspace>;
type AgentRun = NonNullable<Workspace["selectedRunQuery"]["data"]>;

type Props = { run: AgentRun; setTab: (tab: "configure" | "run" | "trace" | "sources" | "output") => void };

function OutputText({ text }: { text: string }) {
    const long = text.length > 900;
    return (
        <>
            <p
                className={
                    long
                        ? "line-clamp-6 whitespace-pre-wrap break-words text-sm/5"
                        : "whitespace-pre-wrap break-words text-sm/5"
                }
            >
                {text}
            </p>
            {long && (
                <AdvancedSettings title="Full output">
                    <p className="whitespace-pre-wrap break-words pt-2 text-sm/5">{text}</p>
                </AdvancedSettings>
            )}
        </>
    );
}

export function AgentOutputDetails({ run: selectedRun, setTab }: Props) {
    const output = selectedRun.output_text?.trim();
    return (
        <SectionCard title="Output" description="Final generated artifact — separate from Trace.">
            <Stack gap="md">
                <div className="flex flex-row flex-wrap gap-2">
                    <RunStatusBadge status={selectedRun.status} />
                    <Badge variant="outline">
                        {selectedRun.provider_key}/{selectedRun.model_name}
                    </Badge>
                    <Button variant="ghost" onClick={() => setTab("trace")} type="button">
                        View trace
                    </Button>
                    <Button variant="ghost" onClick={() => setTab("sources")} type="button">
                        View sources
                    </Button>
                </div>

                {output ? (
                    <OutputText text={output} />
                ) : (
                    <p className="whitespace-pre-wrap break-words text-sm/5">
                        {selectedRun.output_json ? "Structured JSON output (see Raw below)." : "—"}
                    </p>
                )}

                {selectedRun.output_json ? (
                    <div className="flex min-w-0 flex-col gap-2">
                        {recordToKeyValueItems(selectedRun.output_json).length ? (
                            <KeyValueList dense items={recordToKeyValueItems(selectedRun.output_json)} />
                        ) : null}
                        <AdvancedSettings title="Raw JSON artifact">
                            <div className="pt-2">
                                <JsonBlock data={selectedRun.output_json} />
                            </div>
                        </AdvancedSettings>
                    </div>
                ) : null}
            </Stack>
        </SectionCard>
    );
}
