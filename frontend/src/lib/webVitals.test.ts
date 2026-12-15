import { describe, expect, it, vi } from "vitest";
import { sendFrontendTelemetry, startWebVitals } from "./webVitals";

describe("web vitals monitoring", () => {
    it("is safe when the browser does not expose PerformanceObserver", () => {
        const original = globalThis.PerformanceObserver;
        // @ts-expect-error test environment override
        globalThis.PerformanceObserver = undefined;
        expect(() => startWebVitals()).not.toThrow();
        globalThis.PerformanceObserver = original;
    });

    it("sends bounded frontend telemetry payloads", async () => {
        const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(null, { status: 204 }));

        sendFrontendTelemetry({ event_type: "web_vital", metric: "LCP", rating: "good", value: 1200 });

        expect(fetchMock).toHaveBeenCalledWith(
            "/api/v1/observability/frontend-events",
            expect.objectContaining({ method: "POST", credentials: "omit" }),
        );
        fetchMock.mockRestore();
    });
});
