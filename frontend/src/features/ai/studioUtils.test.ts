import { describe, expect, it } from "vitest";
import {
    aiRunDraftSchema,
    datasetCaseDraftSchema,
    evaluationRunsPollInterval,
    parseJsonObject,
    promptVersionDraftSchema,
} from "./studioUtils";
import type { AiEvaluationRun } from "./evaluationsApi";

const baseRun: AiEvaluationRun = {
    id: "run-1",
    dataset_id: "ds-1",
    prompt_version_id: "v1",
    status: "completed",
    total_cases: 5,
    attempted_cases: 5,
    successful_cases: 5,
    errored_cases: 0,
    cancelled_cases: 0,
    passed_cases: 5,
    average_score: 1,
    created_at: "2024-01-01T00:00:00Z",
    completed_at: null,
    items: [],
};

function run(status: AiEvaluationRun["status"], createdAt = baseRun.created_at): AiEvaluationRun {
    return { ...baseRun, status, created_at: createdAt };
}

describe("AI Studio validation", () => {
    it("accepts a bounded run draft", () => {
        const result = aiRunDraftSchema.safeParse({
            prompt_template_key: "summary",
            variables_json: '{"task":"summarize"}',
            retrieval_query: "policy",
            top_k: "4",
            review_required: false,
        });
        expect(result.success).toBe(true);
    });

    it("rejects arrays and out-of-range retrieval limits", () => {
        const result = aiRunDraftSchema.safeParse({
            prompt_template_key: "summary",
            variables_json: "[]",
            retrieval_query: "",
            top_k: "21",
            review_required: false,
        });
        expect(result.success).toBe(false);
    });

    it("validates numeric prompt version constraints", () => {
        const result = promptVersionDraftSchema.safeParse({
            provider_key: "local",
            model_name: "model",
            system_prompt: "",
            user_prompt_template: "{{task}}",
            variable_names: "task",
            response_format: "text",
            temperature: "3",
            rollout_percentage: "100",
            is_published: true,
            input_cost_per_million: "0",
            output_cost_per_million: "0",
        });
        expect(result.success).toBe(false);
    });

    it("allows retrieval-only evaluation cases", () => {
        const result = datasetCaseDraftSchema.safeParse({
            input_variables_json: "{}",
            retrieval_query: "return policy",
            expected_chunk_ids: "chunk-1",
            expected_output_text: "",
            expected_output_json: "",
            notes: "",
        });
        expect(result.success).toBe(true);
        expect(parseJsonObject("{}")).toEqual({});
    });
});

describe("evaluation run polling", () => {
    const now = Date.parse("2024-01-01T00:05:00Z");

    it("polls queued runs", () => {
        expect(evaluationRunsPollInterval([run("queued")], now)).not.toBe(false);
    });

    it("polls running runs", () => {
        expect(evaluationRunsPollInterval([run("running")], now)).not.toBe(false);
    });

    it("stops polling when all runs are terminal", () => {
        expect(
            evaluationRunsPollInterval(
                [run("completed"), run("partially_failed"), run("failed"), run("cancelled")],
                now,
            ),
        ).toBe(false);
    });

    it("stops polling when there are no runs", () => {
        expect(evaluationRunsPollInterval([], now)).toBe(false);
        expect(evaluationRunsPollInterval(undefined, now)).toBe(false);
    });

    it("uses adaptive intervals as the run ages", () => {
        const fresh = evaluationRunsPollInterval([run("running", "2024-01-01T00:04:58Z")], now);
        const aged = evaluationRunsPollInterval([run("running", "2023-12-31T23:00:00Z")], now);
        expect(fresh).not.toBe(false);
        expect(aged).not.toBe(false);
        expect(fresh).toBeLessThan(aged as number);
    });
});
