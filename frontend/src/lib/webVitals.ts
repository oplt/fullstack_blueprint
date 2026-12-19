import { createEventBuffer } from "./eventBuffer";

type WebVitalName = "FCP" | "LCP" | "CLS" | "INP";
type WebVitalMetric = {
    name: WebVitalName;
    value: number;
    rating: "good" | "needs-improvement" | "poor";
    navigationId?: string;
};

export type WebVitalsOptions = {
    onMetric?: (metric: WebVitalMetric) => void;
    onError?: (kind: "javascript_error" | "unhandled_rejection") => void;
    sampleRate?: number;
};

type FrontendTelemetryEvent = {
    event_type: "page_view" | "web_vital" | "javascript_error" | "unhandled_rejection";
    metric?: WebVitalName;
    rating?: WebVitalMetric["rating"];
    value?: number;
};

function normalizedRoute() {
    if (typeof window === "undefined") return "/";
    return window.location.pathname
        .replace(/[0-9a-f]{8}-[0-9a-f-]{27,}/gi, ":id")
        .replace(/\/\d+(?=\/|$)/g, "/:id")
        .slice(0, 160);
}

export function sendFrontendTelemetry(event: FrontendTelemetryEvent) {
    eventBuffer.track({ ...event, route: normalizedRoute() });
}

const eventBuffer = createEventBuffer<FrontendTelemetryEvent & { route: string }>(async (events) => {
    const apiBase = import.meta.env.VITE_API_BASE ?? "/api/v1";
    const response = await fetch(`${apiBase}/observability/frontend-events`, {
        method: "POST",
        credentials: "omit",
        keepalive: true,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ events }),
    });
    return response.ok || (response.status >= 400 && response.status < 500);
});

if (typeof window !== "undefined") {
    window.addEventListener("pagehide", () => {
        void eventBuffer.flush();
    });
}

const RATING_THRESHOLDS: Record<WebVitalName, readonly [number, number]> = {
    CLS: [0.1, 0.25],
    INP: [200, 500],
    LCP: [2500, 4000],
    FCP: [1800, 3000],
};

function rating(name: WebVitalName, value: number): WebVitalMetric["rating"] {
    const [good, needsImprovement] = RATING_THRESHOLDS[name];
    if (value <= good) return "good";
    return value <= needsImprovement ? "needs-improvement" : "poor";
}

function emit(name: WebVitalName, value: number, options: WebVitalsOptions) {
    if (Math.random() > (options.sampleRate ?? 1)) return;
    const metric: WebVitalMetric = {
        name,
        value,
        rating: rating(name, value),
        navigationId: typeof performance !== "undefined" ? performance.timeOrigin.toString() : undefined,
    };
    options.onMetric?.(metric);
    if (typeof window !== "undefined") window.dispatchEvent(new CustomEvent("blueprint:web-vital", { detail: metric }));
}

/** Observe browser vitals without adding a telemetry vendor or sending sensitive data. */
export function startWebVitals(options: WebVitalsOptions = {}): () => void {
    if (typeof window === "undefined" || typeof PerformanceObserver === "undefined") return () => undefined;
    const observers: PerformanceObserver[] = [];
    const observe = (
        type: string,
        callback: (entries: PerformanceObserverEntryList) => void,
        options?: PerformanceObserverInit,
    ) => {
        try {
            const observer = new PerformanceObserver((list) => callback(list));
            observer.observe({ type, buffered: true, ...options });
            observers.push(observer);
        } catch {
            /* unsupported entry type */
        }
    };
    observe("paint", (list) => {
        const first = list.getEntriesByName("first-contentful-paint")[0];
        if (first) emit("FCP", first.startTime, options);
    });
    observe("largest-contentful-paint", (list) => {
        const entries = list.getEntries();
        const last = entries[entries.length - 1];
        if (last) emit("LCP", last.startTime, options);
    });
    let cls = 0;
    observe("layout-shift", (list) => {
        for (const entry of list.getEntries() as Array<PerformanceEntry & { value?: number; hadRecentInput?: boolean }>)
            if (!entry.hadRecentInput) cls += entry.value ?? 0;
        emit("CLS", cls, options);
    });
    observe(
        "event",
        (list) => {
            const entries = list.getEntries() as Array<PerformanceEntry & { duration?: number }>;
            const last = entries[entries.length - 1];
            if (last?.duration) emit("INP", last.duration, options);
        },
        { durationThreshold: 40 } as PerformanceObserverInit,
    );
    const onError = () => options.onError?.("javascript_error");
    const onUnhandledRejection = () => options.onError?.("unhandled_rejection");
    window.addEventListener("error", onError);
    window.addEventListener("unhandledrejection", onUnhandledRejection);
    return () => {
        observers.forEach((observer) => observer.disconnect());
        window.removeEventListener("error", onError);
        window.removeEventListener("unhandledrejection", onUnhandledRejection);
    };
}
