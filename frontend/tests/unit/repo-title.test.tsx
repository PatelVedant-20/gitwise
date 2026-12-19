import { act, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RepoShell } from "@/components/repos/repo-shell";
import { RepoTitle } from "@/components/repos/repo-title";
import { ApiError } from "@/lib/api/error";
import { api } from "@/lib/api/endpoints";
import { makeRepo, renderWithClient } from "../helpers/render";

let pathname = "/repos/3";
vi.mock("next/navigation", () => ({
  usePathname: () => pathname,
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("@/lib/api/endpoints", async (original) => {
  const real = await original<typeof import("@/lib/api/endpoints")>();
  return {
    ...real,
    api: { ...real.api, getRepo: vi.fn(), listRepos: vi.fn() },
  };
});
vi.mock("@/lib/repos/follow-job", async (original) => {
  const real = await original<typeof import("@/lib/repos/follow-job")>();
  return {
    ...real,
    followJob: vi.fn(() => new Promise<void>(() => undefined)),
  };
});

const getRepo = vi.mocked(api.getRepo);
const repo = { id: 3, owner: "pallets", name: "flask" };

beforeEach(() => {
  pathname = "/repos/3";
  document.title = "Overview · GitWise";
  getRepo.mockReset();
});
afterEach(() => vi.restoreAllMocks());

describe("RepoTitle", () => {
  it.each([
    ["/repos/3", "pallets/flask — Overview · GitWise"],
    ["/repos/3/chat", "pallets/flask — Chat · GitWise"],
    ["/repos/3/files", "pallets/flask — Files · GitWise"],
    ["/repos/3/graph", "pallets/flask — Graph · GitWise"],
    ["/repos/3/analysis", "pallets/flask — Analysis · GitWise"],
  ])("%s sets %s", (path, expected) => {
    pathname = path;
    render(<RepoTitle repo={repo} />);
    expect(document.title).toBe(expected);
  });

  it("renders nothing and moves no focus", () => {
    const { container } = render(<RepoTitle repo={repo} />);
    expect(container).toBeEmptyDOMElement();
    expect(document.body).toHaveFocus();
    expect(document.querySelector("[aria-live]")).toBeNull();
  });

  it("follows the section when the person switches tab", () => {
    const { rerender } = render(<RepoTitle repo={repo} />);
    pathname = "/repos/3/files";
    rerender(<RepoTitle repo={repo} />);
    expect(document.title).toBe("pallets/flask — Files · GitWise");
  });

  it("puts its title back when the framework writes the static one on navigation", async () => {
    render(<RepoTitle repo={repo} />);
    act(() => {
      document.title = "Overview · GitWise";
    });
    await waitFor(() =>
      expect(document.title).toBe("pallets/flask — Overview · GitWise"),
    );
  });

  it("does not write the title again when the repository data is unchanged", () => {
    const write = vi.spyOn(Document.prototype, "title", "set");
    const { rerender } = render(<RepoTitle repo={repo} />);
    const writes = write.mock.calls.length;
    expect(writes).toBe(1);
    // New object, same name and id: as a refetch with identical data would give.
    rerender(<RepoTitle repo={{ ...repo }} />);
    rerender(<RepoTitle repo={{ ...repo }} />);
    expect(write).toHaveBeenCalledTimes(writes);
  });

  it("resets to the static title on leaving, but never overwrites another page's title", () => {
    const first = render(<RepoTitle repo={repo} />);
    first.unmount();
    expect(document.title).toBe("Overview · GitWise");

    const second = render(<RepoTitle repo={repo} />);
    document.title = "Repositories · GitWise"; // The next page has already set its own.
    second.unmount();
    expect(document.title).toBe("Repositories · GitWise");
  });
});

describe("repository page titles", () => {
  it("keeps the static title until the repository has loaded, then sets the full one", async () => {
    let finish: (value: ReturnType<typeof makeRepo>) => void = () => undefined;
    getRepo.mockReturnValue(new Promise((resolve) => (finish = resolve)));
    renderWithClient(
      <RepoShell id="3">
        <p>page</p>
      </RepoShell>,
    );
    expect(await screen.findByRole("status")).toBeInTheDocument();
    expect(document.title).toBe("Overview · GitWise");

    await act(async () =>
      finish(makeRepo({ id: 3, owner: "pallets", name: "flask" })),
    );
    await waitFor(() =>
      expect(document.title).toBe("pallets/flask — Overview · GitWise"),
    );
  });

  it("keeps the static title when loading fails", async () => {
    getRepo.mockRejectedValue(
      new ApiError({ status: 503, code: "x", message: "down" }),
    );
    renderWithClient(
      <RepoShell id="3">
        <p>page</p>
      </RepoShell>,
    );
    await screen.findByRole("alert");
    expect(document.title).toBe("Overview · GitWise");
  });

  it("keeps the static title for a repository that is not found", async () => {
    getRepo.mockRejectedValue(
      new ApiError({ status: 404, code: "not_found", message: "nope" }),
    );
    renderWithClient(
      <RepoShell id="3">
        <p>page</p>
      </RepoShell>,
    );
    await screen.findByRole("heading", { name: "Repository not found" });
    expect(document.title).toBe("Overview · GitWise");
  });

  it("does not touch the title when a refetch returns the same repository", async () => {
    getRepo.mockResolvedValue(
      makeRepo({ id: 3, owner: "pallets", name: "flask" }),
    );
    const { client } = renderWithClient(
      <RepoShell id="3">
        <p>page</p>
      </RepoShell>,
    );
    await waitFor(() =>
      expect(document.title).toBe("pallets/flask — Overview · GitWise"),
    );

    const write = vi.spyOn(Document.prototype, "title", "set");
    await act(async () => {
      await client.invalidateQueries({ queryKey: ["repos", 3] });
    });
    expect(getRepo.mock.calls.length).toBeGreaterThan(1);
    expect(write).not.toHaveBeenCalled();
  });
});
