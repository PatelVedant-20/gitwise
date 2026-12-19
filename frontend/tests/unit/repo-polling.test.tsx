import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "@/lib/api/endpoints";
import { useRepos } from "@/lib/repos/queries";
import { makeRepo } from "../helpers/render";

vi.mock("@/lib/api/endpoints", async (original) => {
  const real = await original<typeof import("@/lib/api/endpoints")>();
  return { ...real, api: { ...real.api, listRepos: vi.fn() } };
});
const listRepos = vi.mocked(api.listRepos);

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

const page = (...items: ReturnType<typeof makeRepo>[]) => ({
  items,
  total: items.length,
  limit: 100,
  offset: 0,
});

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  listRepos.mockReset();
});
afterEach(() => vi.useRealTimers());

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

describe("useRepos polling", () => {
  it("does not poll when everything is settled", async () => {
    listRepos.mockResolvedValue(page(makeRepo()));
    renderHook(() => useRepos(), { wrapper });
    await advance(100);
    await advance(60_000);
    expect(listRepos).toHaveBeenCalledTimes(1);
  });

  it("polls every 3 seconds at first, then slows down while nothing changes", async () => {
    listRepos.mockResolvedValue(
      page(makeRepo({ job: { stage: "parsing", progress: 10 } })),
    );
    renderHook(() => useRepos(), { wrapper });
    await advance(100);
    expect(listRepos).toHaveBeenCalledTimes(1);
    await advance(3100);
    expect(listRepos).toHaveBeenCalledTimes(2);
    // The second wait is longer than the first (4.5 s), so 3 more seconds is not enough.
    await advance(3000);
    expect(listRepos).toHaveBeenCalledTimes(2);
    await advance(1600);
    expect(listRepos).toHaveBeenCalledTimes(3);
  });

  it("stops polling once every repository has settled", async () => {
    listRepos.mockResolvedValueOnce(
      page(makeRepo({ id: 1, job: { stage: "parsing", progress: 10 } })),
    );
    listRepos.mockResolvedValue(page(makeRepo({ id: 1 })));
    renderHook(() => useRepos(), { wrapper });
    await advance(100);
    await advance(3100);
    expect(listRepos).toHaveBeenCalledTimes(2);
    await advance(60_000);
    expect(listRepos).toHaveBeenCalledTimes(2);
  });

  it("polls a quota wait no faster than every 15 seconds", async () => {
    listRepos.mockResolvedValue(
      page(
        makeRepo({
          job: {
            stage: "embedding",
            progress: 40,
            error_code: "waiting_for_quota",
          },
        }),
      ),
    );
    renderHook(() => useRepos(), { wrapper });
    await advance(100);
    await advance(10_000);
    expect(listRepos).toHaveBeenCalledTimes(1);
    await advance(5500);
    expect(listRepos).toHaveBeenCalledTimes(2);
  });
});
