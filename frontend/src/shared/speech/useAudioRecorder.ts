import { useCallback, useEffect, useRef, useState } from "react";
import WaveSurfer from "wavesurfer.js";
import RecordPlugin from "wavesurfer.js/dist/plugins/record.esm.js";
import type { SpeechLimits, SpeechStatus } from "./types";

const MAX_AUDIO_MS = 60_000;
const MAX_SESSION_MS = 120_000;
const MAX_AUDIO_BYTES = 5 * 1024 * 1024;
const STOP_WATCHDOG_MS = 5_000;
const CHUNK_MS = 1_000;
const RECOVERY_TTL_MS = 24 * 60 * 60 * 1_000;
const DB_NAME = "blueprint-speech-recovery";
const STORE = "audio-checkpoints";

/** Supply an authenticated user/workspace scope; omit for private, memory-only capture. */
type RecoveryOptions = {
    recoveryScope?: string;
    /** Opt-in incremental chunk hook; the short voice recorder leaves it unset. */
    onChunk?: (blob: Blob, sequence: number, elapsedMs: number) => void;
};

type Checkpoint = {
    scope: string;
    id: string;
    sequence: number;
    blob: Blob;
    elapsedMs: number;
    createdAt: number;
    expiresAt: number;
    totalBytes?: number;
};

type Recovery = {
    id: string;
    createdAt: number;
    elapsedMs: number;
    bytes: number;
    finalized: boolean;
};

type Journal = {
    scope: string;
    id: string;
    createdAt: number;
    nextSequence: number;
    tail: Promise<void>;
};

type Session = {
    wave: WaveSurfer;
    recorder: RecordPlugin;
    disposed: boolean;
    finishing: boolean;
    micStopped: boolean;
    recorded: boolean;
    started: boolean;
    bytes: number;
    elapsedMs: number;
    chunkSequence: number;
    journal: Journal | null;
    stop: () => void;
    sessionTimer?: ReturnType<typeof setTimeout>;
    stopWatchdog?: ReturnType<typeof setTimeout>;
    listeners: Array<() => void>;
};

function openRecoveryDb(): Promise<IDBDatabase> {
    return new Promise((resolve, reject) => {
        if (typeof indexedDB === "undefined") {
            reject(new Error("IndexedDB is unavailable"));
            return;
        }
        const request = indexedDB.open(DB_NAME, 1);
        let blocked = false;
        request.onupgradeneeded = () => {
            const store = request.result.createObjectStore(STORE, { keyPath: ["scope", "id", "sequence"] });
            store.createIndex("scope", "scope");
            store.createIndex("expiresAt", "expiresAt");
        };
        request.onblocked = () => {
            blocked = true;
            reject(new Error("Recovery database is blocked"));
        };
        request.onerror = () => reject(request.error ?? new Error("Recovery database unavailable"));
        request.onsuccess = () => {
            if (blocked) request.result.close();
            else resolve(request.result);
        };
    });
}

async function withStore<T>(mode: IDBTransactionMode, operation: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
    const db = await openRecoveryDb();
    try {
        return await new Promise<T>((resolve, reject) => {
            const transaction = db.transaction(STORE, mode);
            transaction.onabort = () => reject(transaction.error ?? new Error("Recovery transaction aborted"));
            transaction.onerror = () => reject(transaction.error ?? new Error("Recovery transaction failed"));
            const request = operation(transaction.objectStore(STORE));
            // Resolve only after the transaction commits, not after the individual put succeeds.
            transaction.oncomplete = () => resolve(request.result);
        });
    } finally {
        db.close();
    }
}

function recordingRange(scope: string, id: string): IDBKeyRange {
    return IDBKeyRange.bound([scope, id, -1], [scope, id, Number.MAX_SAFE_INTEGER]);
}

async function pruneExpired(): Promise<void> {
    await withStore("readwrite", (store) => {
        const request = store.index("expiresAt").openCursor(IDBKeyRange.upperBound(Date.now()));
        request.onsuccess = () => {
            const cursor = request.result;
            if (!cursor) return;
            cursor.delete();
            cursor.continue();
        };
        return request;
    });
}

function deleteRecording(scope: string, id: string): Promise<undefined> {
    return withStore("readwrite", (store) => store.delete(recordingRange(scope, id)));
}

function createJournal(scope: string): Journal {
    const createdAt = Date.now();
    return { scope, id: crypto.randomUUID(), createdAt, nextSequence: 0, tail: Promise.resolve() };
}

function enqueueCheckpoint(journal: Journal, operation: () => Promise<unknown>, onError: () => void) {
    // Serialize writes so finalization and deletion cannot race older chunks.
    journal.tail = journal.tail.then(async () => {
        try {
            await operation();
        } catch {
            onError();
        }
    });
}

function checkpoint(
    journal: Journal,
    blob: Blob,
    elapsedMs: number,
    options: { final: boolean; onError: () => void; keepChunks?: boolean; totalBytes?: number },
) {
    const { final, onError, keepChunks = false, totalBytes } = options;
    const entry: Checkpoint = {
        scope: journal.scope,
        id: journal.id,
        sequence: final ? -1 : journal.nextSequence++,
        blob,
        elapsedMs,
        createdAt: journal.createdAt,
        expiresAt: journal.createdAt + RECOVERY_TTL_MS,
        totalBytes,
    };
    enqueueCheckpoint(
        journal,
        () =>
            withStore("readwrite", (store) => {
                // Meeting uploads must retain their exact segment boundaries for recovery.
                if (final && !keepChunks) store.delete(recordingRange(entry.scope, entry.id));
                return store.put(entry);
            }),
        onError,
    );
}

function addRecoveryEntry(result: Map<string, Recovery>, entry: Checkpoint): void {
    if (entry.expiresAt <= Date.now()) return;
    const previous = result.get(entry.id);
    const finalized = entry.sequence === -1;
    if (previous?.finalized) return;
    result.set(entry.id, {
        id: entry.id,
        createdAt: entry.createdAt,
        elapsedMs: Math.max(entry.elapsedMs, previous?.elapsedMs ?? 0),
        bytes: recoveryBytes(entry, previous),
        finalized,
    });
}

async function recoverySummaries(scope: string): Promise<Recovery[]> {
    const db = await openRecoveryDb();
    const result = new Map<string, Recovery>();
    try {
        await new Promise<void>((resolve, reject) => {
            const transaction = db.transaction(STORE, "readonly");
            transaction.oncomplete = () => resolve();
            transaction.onabort = () => reject(transaction.error ?? new Error("Recovery transaction aborted"));
            transaction.onerror = () => reject(transaction.error ?? new Error("Recovery transaction failed"));
            const request = transaction.objectStore(STORE).index("scope").openCursor(IDBKeyRange.only(scope));
            request.onerror = () => reject(request.error ?? new Error("Recovery cursor failed"));
            request.onsuccess = () => {
                const cursor = request.result;
                if (!cursor) return;
                addRecoveryEntry(result, cursor.value as Checkpoint);
                cursor.continue();
            };
        });
    } finally {
        db.close();
    }
    return Array.from(result.values()).sort((a, b) => b.createdAt - a.createdAt);
}

function recoveryBytes(entry: Checkpoint, previous?: Recovery): number {
    return entry.sequence === -1 ? (entry.totalBytes ?? entry.blob.size) : (previous?.bytes ?? 0) + entry.blob.size;
}

function nextFrame(): Promise<void> {
    if (typeof requestAnimationFrame !== "function") return Promise.resolve();
    return new Promise((resolve) => {
        let first = 0;
        let second = 0;
        const finish = () => {
            clearTimeout(timer);
            cancelAnimationFrame(first);
            cancelAnimationFrame(second);
            resolve();
        };
        const timer = setTimeout(finish, 150);
        first = requestAnimationFrame(() => {
            second = requestAnimationFrame(finish);
        });
    });
}

function stopMicOnce(session: Session) {
    if (session.micStopped) return;
    session.micStopped = true;
    try {
        session.recorder.stopMic();
    } catch {
        /* already released */
    }
}

function dispose(session: Session) {
    if (session.disposed) return;
    session.disposed = true;
    clearTimeout(session.sessionTimer);
    clearTimeout(session.stopWatchdog);
    for (const off of session.listeners) off();
    session.listeners = [];
    if (session.started && !session.finishing && !session.recorded) {
        session.finishing = true;
        try {
            session.recorder.stopRecording();
        } catch {
            /* already stopped */
        }
    }
    stopMicOnce(session);
    try {
        session.wave.destroy();
    } catch {
        /* already destroyed */
    }
}

/**
 * Short-recording capture with optional, local crash recovery.
 * Existing callers can keep using useAudioRecorder(limits).
 * Recovery consumers must supply a user/workspace-specific scope and remount
 * on authentication/workspace changes. Never use a shared/global scope.
 */
// eslint-disable-next-line complexity
export function useAudioRecorder(limits?: SpeechLimits, options?: RecoveryOptions) {
    const maxAudioMs = limits?.maxAudioMs ?? MAX_AUDIO_MS;
    const maxSessionMs =
        limits?.maxSessionMs ?? (limits?.maxAudioMs ? Math.max(maxAudioMs * 2, 60_000) : MAX_SESSION_MS);
    const maxAudioBytes = limits?.maxAudioBytes ?? MAX_AUDIO_BYTES;
    const scope = options?.recoveryScope?.trim() || undefined;
    const onChunkRef = useRef(options?.onChunk);
    useEffect(() => {
        onChunkRef.current = options?.onChunk;
    }, [options?.onChunk]);
    const waveformRef = useRef<HTMLDivElement>(null);
    const sessionRef = useRef<Session | null>(null);
    const journalRef = useRef<Journal | null>(null);
    const attemptRef = useRef(0);
    const pendingRef = useRef(false);
    const mountedRef = useRef(false);
    const lastScopeRef = useRef(scope);
    const [status, setStatus] = useState<SpeechStatus>("idle");
    const [audio, setAudio] = useState<Blob | null>(null);
    const [captureId, setCaptureId] = useState<string | undefined>();
    const [elapsedMs, setElapsedMs] = useState(0);
    const [recordedBytes, setRecordedBytes] = useState(0);
    const [error, setError] = useState("");
    const [recoveryError, setRecoveryError] = useState("");
    const [recoveries, setRecoveries] = useState<Recovery[]>([]);

    const reset = useCallback(() => {
        const generation = ++attemptRef.current;
        pendingRef.current = false;
        const session = sessionRef.current;
        sessionRef.current = null;
        if (session) dispose(session);
        const journal = journalRef.current;
        journalRef.current = null;
        // Reset is an explicit discard/consumed recording, unlike unmount.
        if (journal) {
            enqueueCheckpoint(
                journal,
                () => deleteRecording(journal.scope, journal.id),
                () => {
                    if (mountedRef.current && attemptRef.current === generation) {
                        setRecoveryError("Could not delete the local recovery copy.");
                    }
                },
            );
            setRecoveries((previous) => previous.filter((item) => item.id !== journal.id));
        }
        setStatus("idle");
        setAudio(null);
        setCaptureId(undefined);
        setElapsedMs(0);
        setRecordedBytes(0);
        setError("");
        setRecoveryError("");
    }, []);

    useEffect(() => {
        mountedRef.current = true;
        if (lastScopeRef.current !== scope) {
            lastScopeRef.current = scope;
            // Account/workspace changes must not retain another scope's audio in React state.
            setAudio(null);
            setCaptureId(undefined);
            setStatus("idle");
            setElapsedMs(0);
            setRecordedBytes(0);
            setError("");
            setRecoveryError("");
            setRecoveries([]);
        }
        return () => {
            mountedRef.current = false;
            attemptRef.current += 1;
            pendingRef.current = false;
            const session = sessionRef.current;
            sessionRef.current = null;
            if (session) dispose(session);
            // Already queued IndexedDB writes may finish. Do not delete them on unmount.
            journalRef.current = null;
        };
    }, [scope]);

    const fail = useCallback((session: Session, message: string) => {
        if (sessionRef.current !== session) return;
        setError(message);
        setStatus("error");
        dispose(session);
        sessionRef.current = null;
    }, []);

    const stop = useCallback(() => {
        const session = sessionRef.current;
        if (!session || session.disposed || session.finishing || !session.started) return;
        session.finishing = true;
        setStatus("stopping");
        session.stopWatchdog = setTimeout(() => {
            if (sessionRef.current !== session || session.recorded) return;
            fail(session, "Recording could not be finalized. Please try again.");
        }, STOP_WATCHDOG_MS);
        try {
            session.recorder.stopRecording();
        } catch {
            fail(session, "Recording could not be stopped.");
        }
    }, [fail]);

    const pause = useCallback(() => {
        const session = sessionRef.current;
        if (!session || session.disposed || session.finishing) return;
        try {
            if (session.recorder.isRecording()) {
                session.recorder.pauseRecording();
                setStatus("paused");
            }
        } catch {
            fail(session, "Recording could not be paused.");
        }
    }, [fail]);

    const resume = useCallback(() => {
        const session = sessionRef.current;
        if (!session || session.disposed || session.finishing) return;
        try {
            if (session.recorder.isPaused()) {
                session.recorder.resumeRecording();
                setStatus("recording");
            }
        } catch {
            fail(session, "Recording could not be resumed.");
        }
    }, [fail]);

    // eslint-disable-next-line complexity
    const start = useCallback(async (): Promise<boolean> => {
        if (sessionRef.current || pendingRef.current || !waveformRef.current) return false;
        const attempt = ++attemptRef.current;
        pendingRef.current = true;
        setError("");
        setRecoveryError("");
        setAudio(null);
        setCaptureId(undefined);
        setElapsedMs(0);
        setRecordedBytes(0);
        setStatus("requesting");
        journalRef.current = null;
        await nextFrame();
        if (attemptRef.current !== attempt) return false;
        const container = waveformRef.current;
        if (!container) {
            pendingRef.current = false;
            setStatus("idle");
            return false;
        }

        let wave: WaveSurfer | null = null;
        let session: Session | null = null;
        try {
            wave = WaveSurfer.create({
                container,
                height: 56,
                waveColor: getComputedStyle(container).color,
                progressColor: getComputedStyle(container).color,
                barWidth: 3,
                barGap: 3,
                barRadius: 2,
                cursorWidth: 0,
                interact: false,
            });
            const recorder = wave.registerPlugin(
                RecordPlugin.create({
                    renderRecordedAudio: false,
                    scrollingWaveform: true,
                    scrollingWaveformWindow: 5,
                    mediaRecorderTimeslice: CHUNK_MS,
                }),
            );
            const journal = scope ? createJournal(scope) : null;
            journalRef.current = journal;
            setCaptureId(journal?.id ?? crypto.randomUUID());
            const current: Session = {
                wave,
                recorder,
                journal,
                disposed: false,
                finishing: false,
                micStopped: false,
                recorded: false,
                started: false,
                bytes: 0,
                elapsedMs: 0,
                chunkSequence: 0,
                listeners: [],
                stop,
            };
            session = current;
            sessionRef.current = current;
            const isCurrent = () => sessionRef.current === current && !current.disposed;
            const onStorageError = () => {
                if (mountedRef.current && attemptRef.current === attempt) {
                    setRecoveryError("Local audio recovery is unavailable. Keep this tab open until upload finishes.");
                    if (onChunkRef.current && current.started && !current.finishing) current.stop();
                }
            };
            if (journal) enqueueCheckpoint(journal, pruneExpired, onStorageError);
            current.listeners.push(
                recorder.on("record-progress", (ms) => {
                    if (!isCurrent()) return;
                    current.elapsedMs = ms;
                    setElapsedMs((previous) => (Math.floor(previous / 1000) === Math.floor(ms / 1000) ? previous : ms));
                    if (ms >= maxAudioMs) current.stop();
                }),
                recorder.on("record-data-available", (blob) => {
                    if (!isCurrent() || current.recorded || !blob.size) return;
                    current.bytes += blob.size;
                    setRecordedBytes(current.bytes);
                    const sequence = current.chunkSequence++;
                    onChunkRef.current?.(blob, sequence, current.elapsedMs);
                    if (current.bytes <= maxAudioBytes && journal) {
                        checkpoint(journal, blob, current.elapsedMs, { final: false, onError: onStorageError });
                    }
                    // Allow a small margin for the final container data. A strict final size check remains mandatory.
                    const margin = Math.min(64 * 1024, Math.floor(maxAudioBytes / 20));
                    if (current.bytes >= maxAudioBytes - margin) current.stop();
                }),
                recorder.on("record-end", (blob) => {
                    if (!isCurrent() || current.recorded) return;
                    current.recorded = true;
                    current.finishing = true;
                    clearTimeout(current.sessionTimer);
                    clearTimeout(current.stopWatchdog);
                    stopMicOnce(current);
                    if (!blob.size || blob.size > maxAudioBytes) {
                        fail(current, blob.size ? "Recording exceeds the maximum size." : "Recording is empty.");
                        return;
                    }
                    if (journal) {
                        const incremental = Boolean(onChunkRef.current);
                        const savedBlob = incremental && current.bytes === blob.size ? new Blob() : blob;
                        checkpoint(journal, savedBlob, current.elapsedMs, {
                            final: true,
                            onError: onStorageError,
                            keepChunks: incremental,
                            totalBytes: blob.size,
                        });
                    }
                    setRecordedBytes(blob.size);
                    setElapsedMs(current.elapsedMs);
                    setAudio(blob);
                    setStatus("recorded");
                }),
            );
            const stream = await recorder.startMic();
            if (!isCurrent()) {
                stream.getTracks().forEach((track) => track.stop());
                return false;
            }
            for (const track of stream.getAudioTracks()) {
                const onEnded = () => {
                    if (!isCurrent() || current.recorded) return;
                    // Previously committed chunks remain available for manual recovery.
                    fail(current, "Microphone disconnected.");
                };
                track.addEventListener("ended", onEnded);
                current.listeners.push(() => track.removeEventListener("ended", onEnded));
            }
            await recorder.startRecording();
            if (!isCurrent()) {
                stream.getTracks().forEach((track) => track.stop());
                return false;
            }
            current.started = true;
            if (!current.finishing && !current.recorded) {
                setStatus("recording");
                current.sessionTimer = setTimeout(() => {
                    if (isCurrent()) stop();
                }, maxSessionMs);
            }
            return true;
        } catch {
            if (session) {
                dispose(session);
                if (sessionRef.current === session) sessionRef.current = null;
            } else if (wave) {
                try {
                    wave.destroy();
                } catch {
                    /* already destroyed */
                }
            }
            if (attemptRef.current === attempt) {
                setError("Microphone unavailable. Check your browser permissions and HTTPS.");
                setStatus("error");
            }
            return false;
        } finally {
            if (attemptRef.current === attempt) pendingRef.current = false;
        }
    }, [scope, stop, fail, maxAudioMs, maxSessionMs, maxAudioBytes]);

    const listRecoveries = useCallback(async () => {
        if (!scope) return [];
        const attempt = attemptRef.current;
        try {
            await journalRef.current?.tail;
            await pruneExpired();
            const items = await recoverySummaries(scope);
            if (mountedRef.current && attemptRef.current === attempt) setRecoveries(items);
            return items;
        } catch {
            if (mountedRef.current && attemptRef.current === attempt)
                setRecoveryError("Could not read local recording recovery.");
            return [];
        }
    }, [scope]);

    const recoveryUpload = useCallback(
        async (id: string) => {
            if (!scope) return { chunks: [], complete: false };
            const journal = journalRef.current;
            if (journal?.id === id) await journal.tail;
            const entries = (await withStore("readonly", (store) =>
                store.getAll(recordingRange(scope, id)),
            )) as Checkpoint[];
            const valid = entries.filter((entry) => entry.expiresAt > Date.now());
            const chunks = valid.filter((entry) => entry.sequence >= 0).sort((a, b) => a.sequence - b.sequence);
            const final = valid.find((entry) => entry.sequence === -1);
            const contiguous = chunks.every((entry, index) => entry.sequence === index);
            const bytes = chunks.reduce((total, entry) => total + entry.blob.size, 0);
            return {
                chunks: chunks.map(({ blob, sequence }) => ({ blob, sequence })),
                complete:
                    chunks.length > 0 &&
                    Boolean(final) &&
                    contiguous &&
                    bytes === (final?.totalBytes ?? final?.blob.size),
            };
        },
        [scope],
    );

    const recoverRecording = useCallback(
        // eslint-disable-next-line complexity
        async (id: string) => {
            if (!scope || pendingRef.current || sessionRef.current) return false;
            const attempt = ++attemptRef.current;
            pendingRef.current = true;
            try {
                const journal = journalRef.current;
                if (journal?.id === id) await journal.tail;
                const entries = (await withStore("readonly", (store) =>
                    store.getAll(recordingRange(scope, id)),
                )) as Checkpoint[];
                if (!mountedRef.current || attemptRef.current !== attempt) return false;
                const valid = entries
                    .filter((entry) => entry.expiresAt > Date.now())
                    .sort((a, b) => a.sequence - b.sequence);
                const final = valid.find((entry) => entry.sequence === -1);
                const parts = final?.blob.size ? [final] : valid.filter((entry) => entry.sequence >= 0);
                if (!parts.length || (!final?.blob.size && parts.some((part, index) => part.sequence !== index))) {
                    throw new Error("Missing recording chunks");
                }
                const blob =
                    final?.blob ??
                    new Blob(
                        parts.map((part) => part.blob),
                        {
                            type: parts.find((part) => part.blob.type)?.blob.type ?? "",
                        },
                    );
                const duration = valid.reduce((max, part) => Math.max(max, part.elapsedMs), 0);
                if (!blob.size || blob.size > maxAudioBytes || duration > maxAudioMs + CHUNK_MS) {
                    throw new Error("Recording exceeds current limits");
                }
                journalRef.current = {
                    scope,
                    id,
                    createdAt: parts[0].createdAt,
                    nextSequence: valid.filter((entry) => entry.sequence >= 0).length,
                    tail: Promise.resolve(),
                };
                setCaptureId(id);
                setError("");
                setRecoveryError(final ? "" : "Recovered incomplete audio. Playback or transcription may fail.");
                setRecordedBytes(blob.size);
                setElapsedMs(duration);
                setAudio(blob);
                setStatus("recorded");
                return true;
            } catch {
                if (mountedRef.current && attemptRef.current === attempt)
                    setRecoveryError("Could not recover this recording.");
                return false;
            } finally {
                if (attemptRef.current === attempt) pendingRef.current = false;
            }
        },
        [scope, maxAudioBytes, maxAudioMs],
    );

    const discardRecovery = useCallback(
        async (id: string) => {
            if (!scope || journalRef.current?.id === id) return false;
            const attempt = attemptRef.current;
            try {
                await deleteRecording(scope, id);
                if (mountedRef.current && attemptRef.current === attempt) {
                    setRecoveries((previous) => previous.filter((item) => item.id !== id));
                }
                return true;
            } catch {
                if (mountedRef.current && attemptRef.current === attempt)
                    setRecoveryError("Could not delete the local recovery copy.");
                return false;
            }
        },
        [scope],
    );

    return {
        waveformRef,
        status,
        audio,
        captureId,
        elapsedMs,
        error,
        start,
        stop,
        pause,
        resume,
        reset,
        recordedBytes,
        recoveryError,
        recoveries,
        listRecoveries,
        recoveryUpload,
        recoverRecording,
        discardRecovery,
    };
}
