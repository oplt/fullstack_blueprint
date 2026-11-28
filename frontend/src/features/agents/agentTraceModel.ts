/**
 * Structured agent trace steps derived from persisted AgentRun fields (Phase 15).
 * Avoid dumping raw logs; synthesize readable thought/action/result steps.
 */

import type { AgentRun } from "@/features/agents/api";
import { formatRunDurationMs } from "@/components/runStatusModel";

type AgentTraceCategory = "plan" | "tool" | "result" | "error" | "meta";

export type AgentTraceStep = {
    id: string;
    category: AgentTraceCategory;
    title: string;
    detail?: string;
    durationMs?: number | null;
    status?: "ok" | "warn" | "error";
};

function inputStep(run: AgentRun): AgentTraceStep | null {
    const userMessage = run.input_messages.find((m) => m.role === "user")?.content;
    if (!userMessage) return null;
    return {
        id: "input",
        category: "plan",
        title: "Task received",
        detail: userMessage.length > 240 ? `${userMessage.slice(0, 240)}…` : userMessage,
        status: "ok",
    };
}

function retrievalSteps(run: AgentRun): AgentTraceStep[] {
    if (run.retrieval_query) {
        return [
            {
                id: "retrieve",
                category: "tool",
                title: "Tool: RAG retrieve",
                detail: `Query: ${run.retrieval_query}`,
                status: run.retrieval_degraded ? "warn" : "ok",
            },
            {
                id: "retrieve-result",
                category: "result",
                title: "Retrieval result",
                detail: retrievalDetail(run),
                status: run.retrieved_chunk_ids.length ? "ok" : "warn",
            },
        ];
    }
    if (run.retrieved_chunk_ids.length > 0) {
        return [
            {
                id: "retrieve-implicit",
                category: "tool",
                title: "Tool: RAG retrieve",
                detail: `${run.retrieved_chunk_ids.length} chunk(s) attached`,
                status: run.retrieval_degraded ? "warn" : "ok",
            },
        ];
    }
    return [];
}

function retrievalDetail(run: AgentRun): string {
    if (run.retrieved_chunk_ids.length === 0) return "No chunks retrieved";
    const base = `${run.retrieved_chunk_ids.length} chunk(s)`;
    return run.injection_chunks_filtered
        ? `${base} · filtered ${run.injection_chunks_filtered} injection chunk(s)`
        : base;
}

function outputStep(run: AgentRun): AgentTraceStep {
    if (run.error_message)
        return { id: "error", category: "error", title: "Error", detail: run.error_message, status: "error" };
    return {
        id: "output",
        category: "result",
        title: "Final output produced",
        detail: run.output_text
            ? `${run.output_text.length} characters`
            : run.output_json
              ? "JSON artifact"
              : "Empty output",
        durationMs: run.latency_ms,
        status: "ok",
    };
}

function memoryStep(run: AgentRun): AgentTraceStep | null {
    if (!run.memory_run_id) return null;
    return {
        id: "memory",
        category: "meta",
        title: "Memory linkage",
        detail: run.memory_run_id,
        status: run.memory_degraded ? "warn" : "ok",
    };
}

function generateStep(run: AgentRun): AgentTraceStep {
    return {
        id: "generate",
        category: "tool",
        title: "Tool: Generate",
        detail: `${run.provider_key} / ${run.model_name}`,
        status: run.error_message ? "error" : "ok",
    };
}

function usageStep(run: AgentRun): AgentTraceStep {
    return {
        id: "usage",
        category: "meta",
        title: "Usage",
        detail: `Tokens ${run.total_tokens} (in ${run.input_tokens} / out ${run.output_tokens}) · latency ${run.latency_ms ?? "—"} ms`,
        durationMs: run.latency_ms,
        status: "ok",
    };
}

export function buildAgentTraceSteps(run: AgentRun): AgentTraceStep[] {
    const steps: AgentTraceStep[] = [];
    const input = inputStep(run);
    if (input) steps.push(input);
    steps.push(...retrievalSteps(run));
    steps.push(generateStep(run));
    const memory = memoryStep(run);
    if (memory) steps.push(memory);
    steps.push(outputStep(run));
    steps.push(usageStep(run));
    return steps;
}

export function agentRunElapsedMs(run: AgentRun): number | null {
    if (run.latency_ms != null) return run.latency_ms;
    if (!run.created_at || !run.completed_at) return null;
    const start = Date.parse(run.created_at);
    const end = Date.parse(run.completed_at);
    if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return null;
    return end - start;
}

export function formatElapsed(ms: number): string {
    return formatRunDurationMs(ms);
}
