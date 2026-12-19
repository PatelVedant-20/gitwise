import { useQuery } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { Providers } from "@/components/providers";
import { ApiError } from "@/lib/api/error";

function Probe({ run }: { run: () => Promise<string> }) {
  const query = useQuery({ queryKey: ["probe"], queryFn: run, retryDelay: 1 });
  if (query.isError) return <p>failed</p>;
  return <p>{query.data ?? "loading"}</p>;
}

describe("Providers", () => {
  it("does not retry a 4xx", async () => {
    const run = vi
      .fn()
      .mockRejectedValue(
        new ApiError({ status: 404, code: "not_found", message: "Missing" }),
      );
    render(
      <Providers>
        <Probe run={run} />
      </Providers>,
    );
    await screen.findByText("failed");
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("retries a network failure twice, then gives up", async () => {
    const run = vi
      .fn()
      .mockRejectedValue(
        new ApiError({ status: 0, code: "network_error", message: "Offline" }),
      );
    render(
      <Providers>
        <Probe run={run} />
      </Providers>,
    );
    await waitFor(() => expect(screen.getByText("failed")).toBeInTheDocument());
    expect(run).toHaveBeenCalledTimes(3);
  });
});
