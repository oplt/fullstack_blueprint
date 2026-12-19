export function createEventBuffer<T>(send: (events: T[]) => Promise<boolean>) {
    const maxBatchSize = 25;
    const maxBufferSize = 250;
    let pending: T[] = [];
    let flushing = false;
    let retryDelay = 5_000;
    let failures = 0;

    async function flush(): Promise<void> {
        if (flushing || pending.length === 0) return;
        flushing = true;
        const batch = pending.splice(0, maxBatchSize);
        try {
            if (await send(batch)) {
                failures = 0;
                retryDelay = 5_000;
            } else {
                retry(batch);
            }
        } catch {
            retry(batch);
        } finally {
            flushing = false;
        }
    }

    function retry(batch: T[]): void {
        failures += 1;
        if (failures >= 5) {
            failures = 0;
            retryDelay = 5_000;
            return;
        }
        pending = [...batch, ...pending].slice(0, maxBufferSize);
        retryDelay = Math.min(5_000 * 2 ** failures, 60_000) + Math.random() * 1_000;
    }

    function track(event: T): void {
        if (pending.length >= maxBufferSize) return;
        pending.push(event);
        if (pending.length >= maxBatchSize && retryDelay <= 5_000) void flush();
    }

    const timer = setInterval(() => {
        if (retryDelay <= 5_000) void flush();
        else retryDelay -= 5_000;
    }, 5_000);

    function dispose(): void {
        clearInterval(timer);
        void flush();
    }

    return { track, flush, dispose };
}
