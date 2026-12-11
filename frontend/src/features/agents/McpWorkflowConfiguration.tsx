import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { listMcpConnections } from "@/api/mcpConnections";
import { SectionCard } from "@/components/Section";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { FormField } from "@/components/ui/form-field";
import { ApiError, apiFetch } from "@/lib/api";
import type {
    AiAgentDefinitionCreate,
    AiAgentDefinitionResponse,
    AiWorkflowRunCreate,
    AiWorkflowRunResponse,
    ToolView,
} from "@/lib/generated/types";
import { queryKeys } from "@/lib/queryKeys";

export function McpWorkflowConfiguration({ owner }: { owner: string }) {
    const [definitionId, setDefinitionId] = useState("");
    return (
        <SectionCard title="Read-only MCP workflow" description="Choose approved tools from one personal account.">
            <WorkflowSetup owner={owner} onSave={setDefinitionId} />
            <WorkflowRunner owner={owner} definitionId={definitionId} onSelect={setDefinitionId} />
        </SectionCard>
    );
}

const definitionsKey = (owner: string) => [...queryKeys.agent.all, owner, "definitions"];

function WorkflowSetup({ owner, onSave }: { owner: string; onSave: (id: string) => void }) {
    const queryClient = useQueryClient();
    const [account, setAccount] = useState("");
    const [reviewed, setReviewed] = useState<Record<string, string>>({});
    const [name, setName] = useState("");
    const [provider, setProvider] = useState("local");
    const [model, setModel] = useState("");
    const connections = useQuery({
        queryKey: queryKeys.mcp.connections(owner),
        queryFn: ({ signal }) => listMcpConnections(signal),
    });
    const accounts = (connections.data ?? []).filter(
        (row) =>
            row.available && row.status === "connected" && row.tools.some((tool) => tool.approved && tool.executable),
    );
    const tools =
        accounts.find((row) => row.id === account)?.tools.filter((tool) => tool.approved && tool.executable) ?? [];
    const stale = Object.entries(reviewed).some(
        ([id, fingerprint]) => !tools.some((tool) => tool.id === id && tool.fingerprint === fingerprint),
    );
    const save = useMutation({
        mutationFn: () => {
            if (stale) throw new Error("Review the current tool revisions before saving.");
            const body: AiAgentDefinitionCreate = {
                name: name.trim(),
                key: `mcp-${crypto.randomUUID()}`,
                model_name: model.trim(),
                provider_key: provider.trim(),
                tool_ids: Object.keys(reviewed),
                reviewed_mcp_fingerprints: reviewed,
            };
            return apiFetch<AiAgentDefinitionResponse>("/agent/definitions", {
                method: "POST",
                body: JSON.stringify(body),
            });
        },
        onSuccess: async (definition) => {
            await queryClient.invalidateQueries({ queryKey: definitionsKey(owner) });
            onSave(definition.id);
            setName("");
        },
    });
    const submit = (event: FormEvent) => {
        event.preventDefault();
        if (canSave) save.mutate();
    };
    const canSave = !save.isPending && !stale && readyToSave(name, model, reviewed);

    return (
        <form className="grid gap-3" onSubmit={submit}>
            <FormField
                as="select"
                label="MCP account"
                value={account}
                onChange={(event) => {
                    setAccount(event.target.value);
                    setReviewed({});
                }}
            >
                <option value="">Select an account</option>
                {accounts.map((entry) => (
                    <option key={entry.id} value={entry.id}>
                        {entry.server_name}
                    </option>
                ))}
            </FormField>
            {connections.isError && <p role="alert">Accounts could not be loaded.</p>}
            <WorkflowToolChoices tools={tools} reviewed={reviewed} setReviewed={setReviewed} />
            {stale && (
                <div role="alert">
                    Tool revisions changed. Clear the selection and review the current tools.
                    <Button type="button" variant="outline" onClick={() => setReviewed({})}>
                        Clear selection
                    </Button>
                </div>
            )}
            <FormField
                label="Workflow name"
                required
                maxLength={255}
                value={name}
                onChange={(event) => setName(event.target.value)}
            />
            <FormField
                label="Provider key"
                required
                value={provider}
                onChange={(event) => setProvider(event.target.value)}
            />
            <FormField
                label="Tool-capable model"
                required
                value={model}
                onChange={(event) => setModel(event.target.value)}
            />
            <Button type="submit" disabled={!canSave}>
                Save MCP workflow
            </Button>
            {save.isError && <p role="alert">{saveError(save.error)}</p>}
        </form>
    );
}

function readyToSave(name: string, model: string, reviewed: Record<string, string>) {
    return !!(name.trim() && model.trim() && Object.keys(reviewed).length);
}

function WorkflowRunner({
    owner,
    definitionId,
    onSelect,
}: {
    owner: string;
    definitionId: string;
    onSelect: (id: string) => void;
}) {
    const [message, setMessage] = useState("");
    const definitions = useQuery({
        queryKey: definitionsKey(owner),
        queryFn: ({ signal }) => apiFetch<AiAgentDefinitionResponse[]>("/agent/definitions", { signal }),
    });
    const run = useMutation({
        mutationFn: (idempotencyKey: string) => {
            const body: AiWorkflowRunCreate = {
                definition_id: definitionId,
                user_message: message.trim(),
                idempotency_key: idempotencyKey,
            };
            return apiFetch<AiWorkflowRunResponse>("/agent/workflow-runs", {
                method: "POST",
                body: JSON.stringify(body),
            });
        },
    });
    const output = run.data?.state.output_text;
    const runStatus = formatRunStatus(run.data, output);
    return (
        <div className="mt-4 grid gap-3">
            <FormField
                as="select"
                label="Saved MCP workflow"
                value={definitionId}
                onChange={(event) => {
                    onSelect(event.target.value);
                    run.reset();
                }}
            >
                <option value="">Select a workflow</option>
                {definitions.data
                    ?.filter((item) => item.is_active && item.tool_ids.some((id) => id.startsWith("mcp_")))
                    .map((item) => (
                        <option key={item.id} value={item.id}>
                            {item.name}
                        </option>
                    ))}
            </FormField>
            <FormField
                label="External workflow request"
                as="textarea"
                value={message}
                onChange={(event) => setMessage(event.target.value)}
            />
            <Button
                type="button"
                variant="outline"
                disabled={!definitionId || !message.trim() || run.isPending}
                onClick={() => run.mutate(crypto.randomUUID())}
            >
                {run.isPending ? "Running…" : "Run MCP workflow"}
            </Button>
            {run.isError && <p role="alert">Workflow could not run. Review the account and tool permissions.</p>}
            {run.data && <p role="status">{runStatus}</p>}
        </div>
    );
}

function saveError(error: unknown) {
    return error instanceof ApiError && error.status === 409
        ? "Tool revisions changed. Refresh and review the account before saving."
        : "Workflow could not be saved. Check the selected tools and model.";
}

function WorkflowToolChoices({
    tools,
    reviewed,
    setReviewed,
}: {
    tools: ToolView[];
    reviewed: Record<string, string>;
    setReviewed: (update: (current: Record<string, string>) => Record<string, string>) => void;
}) {
    if (!tools.length) return null;
    return (
        <fieldset className="grid gap-2">
            <legend>Approved tools</legend>
            {tools.map((tool) => (
                <label key={tool.id} className="flex items-center gap-2">
                    <Checkbox
                        checked={reviewed[tool.id] === tool.fingerprint}
                        onCheckedChange={(checked) =>
                            setReviewed((current) => {
                                const next = { ...current };
                                if (checked) next[tool.id] = tool.fingerprint;
                                else delete next[tool.id];
                                return next;
                            })
                        }
                    />
                    {tool.name} (revision {tool.version ?? 1})
                </label>
            ))}
        </fieldset>
    );
}

function formatRunStatus(run: AiWorkflowRunResponse | undefined, output: unknown) {
    if (run?.status === "completed" && typeof output === "string") return output;
    return `Workflow status: ${run?.status}`;
}
