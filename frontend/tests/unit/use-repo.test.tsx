import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "@/lib/api/endpoints";
import type { FollowOptions } from "@/lib/repos/follow-job";
import { followJob } from "@/lib/repos/follow-job";
import { applyProgress, useRepo } from "@/lib/repos/use-repo";
import { makeRepo } from "../helpers/render";

vi.mock("@/lib/api/endpoints", async (original) => {
  const real = await original<typeof import("@/lib/api/endpoints")>();
  return {
    ...real,
    api: { ...real.api, getRepo: vi.fn(), listRepos: vi.fn() },
  };
});
vi.mock("@/lib/repos/follow-job", async (original) => {
  const real = await original<typeof import("@/lib/repos/follow-job")>();
  return { ...real, followJob: vi.fn() };
});

const getRepo = vi.mocked(api.getRepo);
const follow = vi.mocked(followJob);

const running = (progress = 10, stage: "parsing" | "embedding" = "parsing") =>
  makeRepo({ id: 3, status: "indexing", job: { stage, progress } });

let client: QueryClient;
function wrapper({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

/** The options the hook passed to followJob, so a test can play the server's part. */
const options = (): FollowOptions => follow.mock.calls.at(-1)![0];

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  getRepo.mockReset();
  follow.mockReset();
  follow.mockReturnValue(new Promise(() => undefined));
  vi.mocked(api.listRepos).mockResolvedValue({
    items: [],
    total: 0,
    limit: 100,
    offset: 0,
  });
});
afterEach(() => vi.useRealTimers());

describe("applyProgress", () => {
  it("updates the job and derives too_large from the error code", () => {
    const next = applyProgress(running(), {
      stage: "failed",
      progress: 30,
      error_code: "repo_too_large",
      error: "Too big",
      chunks_embedded: null,
      chunks_to_embed: null,
    });
    expect(next.job).toMatchObject({
      stage: "failed",
      progress: 30,
      too_large: true,
      error: "Too big",
    });
  });

  it("leaves a repository without a job alone", () => {
    const repo = makeRepo({ job: null });
    expect(
      applyProgress(repo, {
        stage: "parsing",
        progress: 1,
        error_code: null,
        error: null,
        chunks_embedded: null,
        chunks_to_embed: null,
      }),
    ).toBe(repo);
  });
});

describe("useRepo", () => {
  it("does not open a stream for a repository that is finished", async () => {
    getRepo.mockResolvedValue(makeRepo({ id: 3 }));
    const { result } = renderHook(() => useRepo(3), { wrapper });
    await waitFor(() => expect(result.current.data?.id).toBe(3));
    expect(follow).not.toHaveBeenCalled();
    expect(result.current.mode).toBe("idle");
  });

  it("does nothing for an invalid id", () => {
    const { result } = renderHook(() => useRepo(null), { wrapper });
    expect(getRepo).not.toHaveBeenCalled();
    expect(result.current.mode).toBe("idle");
  });

  it("follows the job over the stream and shows progress without refetching", async () => {
    getRepo.mockResolvedValue(running());
    const { result } = renderHook(() => useRepo(3), { wrapper });
    await waitFor(() => expect(follow).toHaveBeenCalled());
    expect(options().jobId).toBe(30);

    act(() => options().onConnected?.());
    await waitFor(() => expect(result.current.mode).toBe("live"));

    act(() =>
      options().onEvent({
        stage: "parsing",
        progress: 45,
        error_code: null,
        error: null,
        chunks_embedded: null,
        chunks_to_embed: null,
      }),
    );
    await waitFor(() => expect(result.current.data?.job?.progress).toBe(45));
    // Same stage: the cache is updated in place, with no new request.
    expect(getRepo).toHaveBeenCalledTimes(1);
  });

  it("refetches when the stage changes, so status and counts are current", async () => {
    getRepo.mockResolvedValueOnce(running());
    getRepo.mockResolvedValueOnce(
      makeRepo({
        id: 3,
        status: "ready",
        job: { stage: "embedding", progress: 5 },
      }),
    );
    const { result } = renderHook(() => useRepo(3), { wrapper });
    await waitFor(() => expect(follow).toHaveBeenCalled());

    act(() =>
      options().onEvent({
        stage: "embedding",
        progress: 5,
        error_code: null,
        error: null,
        chunks_embedded: null,
        chunks_to_embed: null,
      }),
    );
    await waitFor(() => expect(getRepo).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(result.current.data?.status).toBe("ready"));
  });

  it("refetches on the final event and then stops following", async () => {
    getRepo.mockResolvedValueOnce(running(90, "embedding"));
    getRepo.mockResolvedValue(makeRepo({ id: 3 }));
    const { result } = renderHook(() => useRepo(3), { wrapper });
    await waitFor(() => expect(follow).toHaveBeenCalled());
    const first = options();

    act(() =>
      first.onEvent({
        stage: "done",
        progress: 100,
        error_code: null,
        error: null,
        chunks_embedded: null,
        chunks_to_embed: null,
      }),
    );
    await waitFor(() => expect(result.current.data?.job?.stage).toBe("done"));
    await waitFor(() => expect(first.signal.aborted).toBe(true));
    expect(result.current.mode).toBe("idle");
    expect(follow).toHaveBeenCalledTimes(1);
  });

  it("closes the stream when the page is left", async () => {
    getRepo.mockResolvedValue(running());
    const { unmount } = renderHook(() => useRepo(3), { wrapper });
    await waitFor(() => expect(follow).toHaveBeenCalled());
    const { signal } = options();
    expect(signal.aborted).toBe(false);
    unmount();
    expect(signal.aborted).toBe(true);
  });

  it("falls back to polling when the stream gives up", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    getRepo.mockResolvedValue(running());
    const { result } = renderHook(() => useRepo(3), { wrapper });
    await waitFor(() => expect(follow).toHaveBeenCalled());
    // While a stream is open there is no polling.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });
    expect(getRepo).toHaveBeenCalledTimes(1);

    act(() => options().onGiveUp("too_many_failures"));
    await waitFor(() => expect(result.current.mode).toBe("polling"));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3100);
    });
    expect(getRepo.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it("polls a repository that has no job yet, because there is no stream to follow", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    getRepo.mockResolvedValue(makeRepo({ id: 3, status: "queued", job: null }));
    renderHook(() => useRepo(3), { wrapper });
    await waitFor(() => expect(getRepo).toHaveBeenCalledTimes(1));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3100);
    });
    expect(getRepo).toHaveBeenCalledTimes(2);
    expect(follow).not.toHaveBeenCalled();
  });
});
