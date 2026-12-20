import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { abortableSleep } from "@/lib/repos/follow-job";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe("abortableSleep", () => {
  it("waits the whole time when nothing aborts it", async () => {
    const done = vi.fn();
    void abortableSleep(1000, new AbortController().signal).then(done);
    await vi.advanceTimersByTimeAsync(999);
    expect(done).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(done).toHaveBeenCalledOnce();
  });

  it("ends at once when the signal aborts, and leaves no timer behind", async () => {
    const controller = new AbortController();
    const done = vi.fn();
    void abortableSleep(60_000, controller.signal).then(done);
    controller.abort();
    await vi.advanceTimersByTimeAsync(0);
    expect(done).toHaveBeenCalledOnce();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("does not wait at all on a signal that is already aborted", async () => {
    const controller = new AbortController();
    controller.abort();
    const done = vi.fn();
    void abortableSleep(60_000, controller.signal).then(done);
    await vi.advanceTimersByTimeAsync(0);
    expect(done).toHaveBeenCalledOnce();
    expect(vi.getTimerCount()).toBe(0);
  });
});
