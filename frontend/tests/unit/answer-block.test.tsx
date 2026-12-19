import { screen, waitFor, within } from "@testing-library/react";
import { QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AnswerBlock } from "@/components/chat/answer-block";
import { ApiError } from "@/lib/api/error";
import { api } from "@/lib/api/endpoints";
import type { FileContent } from "@/lib/api/types";
import { axeViolations } from "../helpers/axe";
import { renderWithClient } from "../helpers/render";

vi.mock("@/lib/api/endpoints", async (original) => {
  const real = await original<typeof import("@/lib/api/endpoints")>();
  return { ...real, api: { ...real.api, getFile: vi.fn() } };
});
const getFile = vi.mocked(api.getFile);

const service = Array.from(
  { length: 30 },
  (_, i) => `service line ${i + 1}`,
).join("\n");
const models = Array.from(
  { length: 10 },
  (_, i) => `models line ${i + 1}`,
).join("\n");

const file = (
  path: string,
  content: string,
  truncated = false,
): FileContent => ({
  path,
  language: "python",
  loc: content.split("\n").length,
  content,
  truncated,
  complexity: null,
  churn: null,
});

beforeEach(() => {
  getFile.mockReset();
  getFile.mockImplementation((_id, path) =>
    Promise.resolve(
      path === "app/service.py" ? file(path, service) : file(path, models),
    ),
  );
});

const ANSWER =
  "It sums prices [app/service.py:L8-L13] and the discount is in `apply_discount` [app/models.py:L2-L2].";

describe("AnswerBlock, checked answer", () => {
  it("renders chips for each citation, with a spoken name that says the lines", async () => {
    renderWithClient(<AnswerBlock repoId={3} text={ANSWER} checked />);
    expect(
      await screen.findByRole("button", {
        name: "app/service.py:L8-L13, lines 8 to 13",
      }),
    ).toHaveTextContent("app/service.py:L8-L13");
    // A single line is "line 2", and shows as L2.
    const single = screen.getByRole("button", {
      name: "app/models.py:L2, line 2",
    });
    expect(single).toHaveTextContent("app/models.py:L2");
    expect(screen.getByText("apply_discount").tagName).toBe("CODE");
  });

  it("shows the first citation's code by default, highlighted, with its own line numbers", async () => {
    const { container } = renderWithClient(
      <AnswerBlock repoId={3} text={ANSWER} checked />,
    );
    const region = await screen.findByRole("region", {
      name: "app/service.py, lines 8 to 13",
    });
    expect(region).toHaveTextContent("service line 8");
    expect(region).toHaveTextContent("service line 13");
    expect(region).not.toHaveTextContent("service line 14");
    expect(region.querySelectorAll("[data-cited]")).toHaveLength(6);
    expect(getFile).toHaveBeenCalledWith(3, "app/service.py");
    expect(await axeViolations(container)).toEqual([]);
  });

  it("previews another reference on hover and on keyboard focus", async () => {
    renderWithClient(<AnswerBlock repoId={3} text={ANSWER} checked />);
    await screen.findByRole("region", {
      name: "app/service.py, lines 8 to 13",
    });
    const second = screen.getByRole("button", {
      name: "app/models.py:L2, line 2",
    });

    await userEvent.hover(second);
    const region = await screen.findByRole("region", {
      name: "app/models.py, line 2",
    });
    expect(region).toHaveTextContent("models line 2");
    expect(second).toHaveAttribute("aria-pressed", "true");

    await userEvent.unhover(second);
    await userEvent.tab(); // Into the first chip.
    const first = screen.getByRole("button", {
      name: "app/service.py:L8-L13, lines 8 to 13",
    });
    first.focus();
    expect(
      await screen.findByRole("region", {
        name: "app/service.py, lines 8 to 13",
      }),
    ).toBeInTheDocument();
    expect(first).toHaveAttribute("aria-pressed", "true");
  });

  it("selects a reference on click, for touch and for people who do not hover", async () => {
    renderWithClient(<AnswerBlock repoId={3} text={ANSWER} checked />);
    await userEvent.click(
      await screen.findByRole("button", { name: "app/models.py:L2, line 2" }),
    );
    expect(
      await screen.findByRole("region", { name: "app/models.py, line 2" }),
    ).toBeInTheDocument();
  });

  it("links the excerpt to the file viewer at those lines", async () => {
    renderWithClient(<AnswerBlock repoId={3} text={ANSWER} checked />);
    expect(
      await screen.findByRole("link", { name: "Open in files" }),
    ).toHaveAttribute("href", "/repos/3/files?path=app%2Fservice.py#L8-L13");
    await userEvent.click(
      screen.getByRole("button", { name: "app/models.py:L2, line 2" }),
    );
    await waitFor(() =>
      expect(
        screen.getByRole("link", { name: "Open in files" }),
      ).toHaveAttribute("href", "/repos/3/files?path=app%2Fmodels.py#L2"),
    );
  });

  it("says how many citations were verified, counting each once", async () => {
    renderWithClient(
      <AnswerBlock
        repoId={3}
        text="A [app/service.py:L1-L2] B [app/service.py:L1-L2] C [app/models.py:L3]."
        checked
      />,
    );
    expect(
      await screen.findByText("2 citations verified against retrieved code"),
    ).toBeInTheDocument();
  });

  it("uses the singular for one, and shows no claim when there are none", async () => {
    const one = renderWithClient(
      <AnswerBlock repoId={3} text="A [app/service.py:L1-L2]." checked />,
    );
    expect(
      await screen.findByText("1 citation verified against retrieved code"),
    ).toBeInTheDocument();
    one.unmount();

    renderWithClient(
      <AnswerBlock repoId={3} text="No references here." checked />,
    );
    expect(screen.queryByText(/verified/)).not.toBeInTheDocument();
    expect(screen.queryByRole("region")).not.toBeInTheDocument();
    expect(getFile).toHaveBeenCalledTimes(1); // Only from the first render.
  });

  it("falls back gracefully when the file cannot be loaded", async () => {
    getFile.mockRejectedValue(
      new ApiError({
        status: 404,
        code: "not_found",
        message: "File not found.",
      }),
    );
    renderWithClient(
      <AnswerBlock repoId={3} text="A [gone.py:L1-L2]." checked />,
    );
    expect(
      await screen.findByText(
        /The cited code could not be loaded\. File not found\./,
      ),
    ).toBeInTheDocument();
    // The chip and the link to open the file are still there.
    expect(
      screen.getByRole("button", { name: "gone.py:L1-L2, lines 1 to 2" }),
    ).toBeInTheDocument();
  });

  it("says when the cited lines are beyond a truncated file", async () => {
    getFile.mockResolvedValue(file("big.py", "a\nb\nc", true));
    renderWithClient(
      <AnswerBlock repoId={3} text="See [big.py:L500-L510]." checked />,
    );
    expect(
      await screen.findByText(
        /lines 500 to 510 are beyond the part of this file that was loaded/,
      ),
    ).toBeInTheDocument();
  });

  it("cuts a very long range and says so", async () => {
    getFile.mockResolvedValue(
      file(
        "long.py",
        Array.from({ length: 300 }, (_, i) => `l${i + 1}`).join("\n"),
      ),
    );
    renderWithClient(
      <AnswerBlock repoId={3} text="See [long.py:L1-L200]." checked />,
    );
    expect(
      await screen.findByText("Showing the first 60 of 200 cited lines."),
    ).toBeInTheDocument();
  });

  it("shows loading first", () => {
    getFile.mockReturnValue(new Promise(() => undefined));
    renderWithClient(
      <AnswerBlock repoId={3} text="See [a.py:L1-L2]." checked />,
    );
    expect(screen.getByRole("status")).toHaveTextContent("Loading a.py");
  });

  it("renders lists and code blocks from the answer", () => {
    renderWithClient(
      <AnswerBlock
        repoId={3}
        text={"Steps:\n- install\n- run\n\n```bash\nnpm test\n```"}
        checked
      />,
    );
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    const code = screen.getByLabelText("bash code");
    expect(within(code).getByText("npm test")).toBeInTheDocument();
  });
});

describe("AnswerBlock, answer still arriving", () => {
  it("shows references as plain markers, not controls, and fetches nothing", async () => {
    const { container } = renderWithClient(
      <AnswerBlock repoId={3} text={ANSWER} checked={false} />,
    );
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(screen.getByText("app/service.py:L8-L13")).toBeInTheDocument();
    expect(screen.queryByText(/verified/)).not.toBeInTheDocument();
    expect(screen.queryByRole("region")).not.toBeInTheDocument();
    expect(getFile).not.toHaveBeenCalled();
    expect(await axeViolations(container)).toEqual([]);
  });

  it("becomes interactive when the same answer is marked checked", async () => {
    const { rerender, client } = renderWithClient(
      <AnswerBlock repoId={3} text={ANSWER} checked={false} />,
    );
    rerender(
      <QueryClientProvider client={client}>
        <AnswerBlock repoId={3} text={ANSWER} checked />
      </QueryClientProvider>,
    );
    expect(
      await screen.findByRole("button", {
        name: "app/service.py:L8-L13, lines 8 to 13",
      }),
    ).toBeInTheDocument();
  });
});
