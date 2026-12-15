import React from "react";
import ReactDOM from "react-dom/client";
import "./index.css";
import { AppProviders } from "./app/providers";
import { AppRouter } from "./app/router";
import { RouteErrorBoundary } from "./app/RouteErrorBoundary";
import { sendFrontendTelemetry, startWebVitals } from "./lib/webVitals";

if (typeof window !== "undefined") {
    startWebVitals({
        sampleRate: import.meta.env.PROD ? 0.1 : 1,
        onMetric: (metric) =>
            sendFrontendTelemetry({
                event_type: "web_vital",
                metric: metric.name,
                rating: metric.rating,
                value: metric.value,
            }),
        onError: (event_type) => sendFrontendTelemetry({ event_type }),
    });
}

ReactDOM.createRoot(document.getElementById("root")!).render(
    <React.StrictMode>
        <AppProviders>
            <RouteErrorBoundary>
                <AppRouter />
            </RouteErrorBoundary>
        </AppProviders>
    </React.StrictMode>,
);
