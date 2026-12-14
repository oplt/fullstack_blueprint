const CSRF_COOKIE_NAME = import.meta.env.VITE_CSRF_COOKIE_NAME || "blueprint_csrf";
const CSRF_HEADER_NAME = import.meta.env.VITE_CSRF_HEADER_NAME || "X-CSRF-Token";
const API_BASE = import.meta.env.VITE_API_BASE ?? "/api/v1";

let refreshPromise: Promise<boolean> | null = null;
const REFRESH_LOCK_NAME = "blueprint-auth-refresh";
let authGeneration = 0;
let logoutInProgress = false;
const SESSION_PROBE_TTL_MS = 10_000;
let verifiedSession: { generation: number; csrf: string; until: number } | null = null;
let sessionProbe: { generation: number; csrf: string; promise: Promise<boolean> } | null = null;

export type ApiErrorDetails = {
    status: number;
    detail: string;
    fieldErrors: Record<string, string[]>;
    correlationId?: string;
    retryAfterMs?: number;
};

export class ApiError extends Error {
    readonly status: number;
    readonly fieldErrors: Record<string, string[]>;
    readonly correlationId?: string;
    readonly retryAfterMs?: number;

    constructor(details: ApiErrorDetails) {
        super(details.detail);
        this.name = "ApiError";
        this.status = details.status;
        this.fieldErrors = details.fieldErrors;
        this.correlationId = details.correlationId;
        this.retryAfterMs = details.retryAfterMs;
    }
}

/**
 * Monotonic identity-generation counter. Every login/logout transition bumps
 * it so in-flight requests and mutation callbacks can detect staleness and
 * refuse to write the previous identity's data into the shared cache.
 */
export function bumpAuthGeneration(): number {
    authGeneration += 1;
    verifiedSession = null;
    return authGeneration;
}

function readCookie(name: string): string | null {
    const prefix = name + "=";
    const cookie = document.cookie
        .split(";")
        .map((part) => part.trim())
        .find((part) => part.startsWith(prefix));
    if (!cookie) return null;
    try {
        const token = decodeURIComponent(cookie.slice(prefix.length));
        // The backend generates URL-safe tokens. An invalid cookie cannot authorize a write.
        return /^[A-Za-z0-9_-]+$/.test(token) ? token : null;
    } catch {
        return null;
    }
}

function request(path: string, options: RequestInit): Promise<Response> {
    options.signal?.throwIfAborted();
    const headers = new Headers(options.headers);
    if (typeof options.body === "string" && !headers.has("Content-Type")) {
        headers.set("Content-Type", "application/json");
    }
    if (!headers.has(CSRF_HEADER_NAME)) {
        const token = readCookie(CSRF_COOKIE_NAME);
        if (token) headers.set(CSRF_HEADER_NAME, token);
    }
    return fetch(API_BASE + path, { ...options, headers, credentials: "include" });
}

function cancelBody(response: Response): Promise<void> {
    return response.body?.cancel().catch(() => undefined) ?? Promise.resolve();
}

async function hasActiveSession(): Promise<boolean> {
    const response = await request("/auth/me", { method: "GET", cache: "no-store" });
    const active = response.ok;
    await cancelBody(response);
    return active;
}

function browserLocks(): LockManager | undefined {
    return typeof navigator !== "undefined" ? navigator.locks : undefined;
}

function isRefreshStale(expectedGeneration: number): boolean {
    return logoutInProgress || expectedGeneration !== authGeneration;
}

function verifySession(generation: number, csrf: string): Promise<boolean> {
    if (
        verifiedSession?.generation === generation &&
        verifiedSession.csrf === csrf &&
        performance.now() < verifiedSession.until
    ) {
        return Promise.resolve(true);
    }
    if (sessionProbe?.generation === generation && sessionProbe.csrf === csrf) return sessionProbe.promise;
    const pending = hasActiveSession()
        .catch(() => false)
        .then((active) => {
            if (active && !isRefreshStale(generation) && csrf === readCookie(CSRF_COOKIE_NAME)) {
                verifiedSession = { generation, csrf, until: performance.now() + SESSION_PROBE_TTL_MS };
            }
            return active;
        })
        .finally(() => {
            if (sessionProbe?.promise === pending) sessionProbe = null;
        });
    sessionProbe = { generation, csrf, promise: pending };
    return pending;
}

async function performRefresh(
    expectedGeneration: number,
    skipInitialSessionProbe: boolean,
    initialCsrfToken: string | null,
): Promise<boolean> {
    if (isRefreshStale(expectedGeneration)) return false;
    if (!skipInitialSessionProbe && (await hasActiveSession().catch(() => false))) return true;
    if (isRefreshStale(expectedGeneration)) return false;
    if (initialCsrfToken !== readCookie(CSRF_COOKIE_NAME)) {
        // Another tab rotated the CSRF token while this tab waited for the
        // refresh lock. Verify the shared session rather than failing the
        // original request; a real logout still degrades to false here.
        return await hasActiveSession().catch(() => false);
    }

    const response = await request("/auth/refresh", { method: "POST" });
    const refreshed = response.ok;
    await cancelBody(response);
    if (isRefreshStale(expectedGeneration)) return false;
    return refreshed || (await hasActiveSession());
}

async function refreshAccessToken(expectedGeneration: number, skipInitialSessionProbe = false): Promise<boolean> {
    const initialCsrfToken = readCookie(CSRF_COOKIE_NAME);
    verifiedSession = null;
    try {
        const locks = browserLocks();
        return locks
            ? await locks.request(REFRESH_LOCK_NAME, () =>
                  performRefresh(expectedGeneration, skipInitialSessionProbe, initialCsrfToken),
              )
            : await performRefresh(expectedGeneration, skipInitialSessionProbe, initialCsrfToken);
    } catch {
        return false;
    }
}

async function waitForRefresh(signal?: AbortSignal | null, skipInitialSessionProbe = false): Promise<boolean> {
    signal?.throwIfAborted();
    if (logoutInProgress) return false;
    const expectedGeneration = authGeneration;
    refreshPromise ??= refreshAccessToken(expectedGeneration, skipInitialSessionProbe).finally(() => {
        refreshPromise = null;
    });
    return waitForSharedRequest(refreshPromise, signal);
}

function waitForSharedRequest(pending: Promise<boolean>, signal?: AbortSignal | null): Promise<boolean> {
    if (!signal) return pending;
    return new Promise<boolean>((resolve, reject) => {
        const cleanup = () => signal.removeEventListener("abort", abort);
        const abort = () => {
            cleanup();
            reject(signal.reason ?? new DOMException("Aborted", "AbortError"));
        };
        signal.addEventListener("abort", abort, { once: true });
        if (signal.aborted) {
            abort();
            return;
        }
        void pending.then(
            (value) => {
                cleanup();
                resolve(value);
            },
            (error) => {
                cleanup();
                reject(error);
            },
        );
    });
}

function isRecord(value: unknown): value is Record<string, unknown> {
    return typeof value === "object" && value !== null;
}

function validationMessage(item: unknown): string {
    return isRecord(item) && typeof item.msg === "string" ? item.msg : String(item);
}

function errorFields(payload: Record<string, unknown>) {
    const result: Record<string, string[]> = Object.create(null);
    if (isRecord(payload.errors)) {
        for (const [key, value] of Object.entries(payload.errors)) {
            if (Array.isArray(value)) result[key] = value.filter((item) => typeof item === "string");
        }
    }
    if (!Array.isArray(payload.detail)) return result;
    for (const item of payload.detail) {
        if (!isRecord(item) || !("loc" in item)) continue;
        const key = Array.isArray(item.loc) ? item.loc.filter((part) => part !== "body").join(".") : "form";
        (result[key] ??= []).push(validationMessage(item));
    }
    return result;
}

function safeCorrelationId(value: unknown): string | undefined {
    return typeof value === "string" && /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(value) ? value : undefined;
}

function retryAfterMs(value: string | null): number | undefined {
    if (!value) return undefined;
    const delay = /^\d+$/.test(value) ? Number(value) * 1000 : Date.parse(value) - Date.now();
    return Number.isFinite(delay) ? Math.min(30_000, Math.max(0, delay)) : undefined;
}

async function parseApiError(response: Response, signal?: AbortSignal | null): Promise<ApiError> {
    const body = await response.text().catch(() => "");
    signal?.throwIfAborted();
    let json: unknown;
    try {
        json = body ? JSON.parse(body) : undefined;
    } catch {
        json = undefined;
    }
    const payload = isRecord(json) ? json : {};
    const detail =
        typeof payload.detail === "string"
            ? payload.detail
            : Array.isArray(payload.detail)
              ? payload.detail.map(validationMessage).join("; ")
              : "Request failed";
    const fieldErrors = errorFields(payload);
    return new ApiError({
        status: response.status,
        detail,
        fieldErrors,
        retryAfterMs: retryAfterMs(response.headers.get("Retry-After")),
        correlationId:
            safeCorrelationId(response.headers.get("X-Correlation-ID")) ??
            safeCorrelationId(response.headers.get("X-Request-ID")) ??
            safeCorrelationId(payload.correlation_id),
    });
}

export type Paginated<T> = {
    items: T[];
    total: number;
    limit: number;
    offset: number;
};

export function paginationParams(options: { limit?: number; offset?: number } = {}): URLSearchParams {
    const search = new URLSearchParams();
    search.set("limit", String(options.limit ?? 20));
    search.set("offset", String(options.offset ?? 0));
    return search;
}

/** Request options intentionally exposed to query functions for cancellation. */
export type ApiRequestOptions = Pick<RequestInit, "signal">;

export async function apiFetch<T>(path: string, options: RequestInit = {}, retry = true): Promise<T> {
    const response = await apiFetchStream(path, options, retry);
    if (response.status === 204) return undefined as T;
    const body = await response.text();
    if (!body.trim()) return undefined as T;
    const contentType = response.headers.get("Content-Type")?.toLowerCase() ?? "";
    if (!contentType.includes("/json") && !contentType.includes("+json")) return body as T;
    return JSON.parse(body) as T;
}

function canRefreshRequest(path: string, options: RequestInit) {
    const route = path.split("?", 1)[0].replace(/\/$/, "");
    const isReadableStream = typeof ReadableStream !== "undefined" && options.body instanceof ReadableStream;
    if (isReadableStream) return false;
    if (route === "/auth/me") return Boolean(readCookie(CSRF_COOKIE_NAME));
    if (route.startsWith("/auth/")) return false;

    const method = (options.method ?? "GET").toUpperCase();
    return method === "GET" || method === "HEAD";
}

function isLogoutRequest(path: string): boolean {
    return path.split("?", 1)[0].replace(/\/$/, "") === "/auth/logout";
}

function needsSessionProbe(path: string, method: string, csrf: string | null): csrf is string {
    return method !== "GET" && method !== "HEAD" && !path.startsWith("/auth/") && Boolean(csrf);
}

async function prepareAuthenticatedWrite(path: string, options: RequestInit): Promise<void> {
    const route = path.split("?", 1)[0].replace(/\/$/, "");
    const method = (options.method ?? "GET").toUpperCase();
    const csrf = readCookie(CSRF_COOKIE_NAME);
    if (!needsSessionProbe(route, method, csrf)) return;
    options.signal?.throwIfAborted();
    const generation = authGeneration;
    const active = await waitForSharedRequest(verifySession(generation, csrf), options.signal);
    if (csrf !== readCookie(CSRF_COOKIE_NAME) || isRefreshStale(generation)) {
        throw new DOMException("Authentication changed", "AbortError");
    }
    if (!active) {
        await waitForRefresh(options.signal, true);
    }
    options.signal?.throwIfAborted();
    if (isRefreshStale(generation)) throw new DOMException("Authentication changed", "AbortError");
}

function rememberSuccessfulSession(response: Response, path: string, generation: number, csrf: string | null): void {
    if (
        response.ok &&
        path.split("?", 1)[0].replace(/\/$/, "") === "/auth/me" &&
        csrf &&
        generation === authGeneration &&
        csrf === readCookie(CSRF_COOKIE_NAME) &&
        !logoutInProgress
    ) {
        verifiedSession = { generation, csrf, until: performance.now() + SESSION_PROBE_TTL_MS };
    }
}

async function requestLogout(path: string, options: RequestInit): Promise<Response> {
    authGeneration += 1;
    verifiedSession = null;
    logoutInProgress = true;
    try {
        const sendLogout = () => request(path, options);
        const locks = browserLocks();
        if (locks) return await locks.request(REFRESH_LOCK_NAME, sendLogout);
        if (refreshPromise) await refreshPromise;
        return await sendLogout();
    } finally {
        logoutInProgress = false;
    }
}

async function retryAfterRefresh(
    response: Response,
    path: string,
    options: RequestInit,
    skipInitialSessionProbe = false,
): Promise<Response> {
    let originalError: ApiError;
    try {
        originalError = await parseApiError(response.clone(), options.signal);
    } finally {
        await cancelBody(response);
    }
    const requestGeneration = authGeneration;
    if (
        !(await waitForRefresh(options.signal, skipInitialSessionProbe)) ||
        requestGeneration !== authGeneration ||
        logoutInProgress
    ) {
        throw originalError;
    }
    options.signal?.throwIfAborted();
    return request(path, options);
}

export async function apiFetchStream(path: string, options: RequestInit = {}, retry = true): Promise<Response> {
    await prepareAuthenticatedWrite(path, options);
    const requestGeneration = authGeneration;
    const requestCsrf = readCookie(CSRF_COOKIE_NAME);
    let response = isLogoutRequest(path) ? await requestLogout(path, options) : await request(path, options);
    if (response.status === 401 && retry && canRefreshRequest(path, options)) {
        verifiedSession = null;
        response = await retryAfterRefresh(
            response,
            path,
            options,
            path.split("?", 1)[0].replace(/\/$/, "") === "/auth/me",
        );
    }
    if (response.status === 401 || response.status === 403) verifiedSession = null;
    rememberSuccessfulSession(response, path, requestGeneration, requestCsrf);
    if (!response.ok) throw await parseApiError(response, options.signal);
    return response;
}
