import http from "k6/http";
import { check } from "k6";

// Executed only against the disposable API created by the Taskfile.
const base = __ENV.BASE_URL;
if (!base || !/^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}$/.test(base)) {
  throw new Error("Explicit disposable loopback BASE_URL required");
}
export const options = {
  scenarios: {
    readiness: {
      executor: "constant-arrival-rate", rate: 10, timeUnit: "1s",
      duration: "30s", preAllocatedVUs: 5, maxVUs: 20,
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.01"], checks: ["rate>0.99"],
    "http_req_duration{endpoint:ready}": ["p(95)<500", "p(99)<1000"],
    "http_req_duration{endpoint:live}": ["p(95)<500", "p(99)<1000"],
    dropped_iterations: ["count==0"],
  },
};
export default function () {
  for (const endpoint of ["live", "ready"]) {
    const response = http.get(`${base}/health/${endpoint}`, { tags: { endpoint } });
    check(response, { [`${endpoint} is healthy`]: (r) => r.status === 200 });
  }
}
