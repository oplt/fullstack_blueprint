import { beforeEach, expect, it, vi } from "vitest";
import { apiFetch } from "@/lib/api";
import { listCalendarItems } from "./api";

vi.mock("@/lib/api", () => ({ apiFetch: vi.fn() }));

beforeEach(() => vi.clearAllMocks());

it("loads every calendar page in order", async () => {
    vi.mocked(apiFetch)
        .mockResolvedValueOnce({ items: [{ id: "first" }], total: 2, limit: 200, offset: 0 })
        .mockResolvedValueOnce({ items: [{ id: "second" }], total: 2, limit: 200, offset: 1 });

    const items = await listCalendarItems("2026-01-01", "2026-01-31");

    expect(items.map((item) => item.id)).toEqual(["first", "second"]);
    expect(apiFetch).toHaveBeenNthCalledWith(
        2,
        "/calendar/items?start_date=2026-01-01&end_date=2026-01-31&limit=200&offset=1",
        undefined,
    );
});
