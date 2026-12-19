import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import ErrorPage from "@/app/error";
import Loading from "@/app/loading";
import NotFound from "@/app/not-found";
import { LoadingRegion, Skeleton } from "@/components/ui/skeleton";
import { axeViolations } from "../helpers/axe";

describe("NotFound", () => {
  it("has one h1 and a way back", async () => {
    const { container } = render(<NotFound />);
    expect(
      screen.getByRole("heading", {
        level: 1,
        name: "This page does not exist",
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Go to the start page" }),
    ).toHaveAttribute("href", "/");
    expect(await axeViolations(container)).toEqual([]);
  });
});

describe("ErrorPage", () => {
  it("says something calm, never the cause, and offers a retry", async () => {
    const reset = vi.fn();
    const error = Object.assign(new Error("TypeError: secret internals"), {
      digest: "abc123",
    });
    const { container } = render(<ErrorPage error={error} reset={reset} />);

    expect(
      screen.getByRole("heading", { level: 1, name: "Something went wrong" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(container).not.toHaveTextContent("secret internals");
    expect(screen.getByText("Reference: abc123")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(reset).toHaveBeenCalledOnce();
    expect(await axeViolations(container)).toEqual([]);
  });

  it("omits the reference when there is none", () => {
    render(<ErrorPage error={new Error("x")} reset={() => undefined} />);
    expect(screen.queryByText(/Reference:/)).not.toBeInTheDocument();
  });
});

describe("loading pattern", () => {
  it("announces one status message and hides the skeleton blocks", async () => {
    const { container } = render(<Loading />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading the page");
    expect(
      container.querySelectorAll("[aria-hidden='true']").length,
    ).toBeGreaterThan(0);
    expect(await axeViolations(container)).toEqual([]);
  });

  it("takes a label for what is loading", () => {
    render(
      <LoadingRegion label="Loading repositories">
        <Skeleton className="h-4" />
      </LoadingRegion>,
    );
    expect(screen.getByRole("status")).toHaveTextContent(
      "Loading repositories",
    );
  });
});
