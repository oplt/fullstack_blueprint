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

        for (let index = 0; index < 25; index += 1) {
            sendFrontendTelemetry({ event_type: "page_view" });
        }

        await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledOnce());

        expect(fetchMock).toHaveBeenCalledWith(
            "/api/v1/observability/frontend-events",
            expect.objectContaining({
                method: "POST",
                credentials: "omit",
                body: JSON.stringify({
                    events: Array.from({ length: 25 }, () => ({ event_type: "page_view", route: "/" })),
                }),
            }),
        );
        fetchMock.mockRestore();
    });
});
