import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import {
  CodeViewer,
  LINE_HEIGHT,
  WINDOW_FROM,
} from "@/components/files/code-viewer";
import { axeViolations } from "../helpers/axe";

const make = (n: number) =>
  Array.from({ length: n }, (_, i) => `line ${i + 1}`).join("\n");

describe("CodeViewer", () => {
  it("draws a small file whole, with the cited range marked and spoken", async () => {
    const { container } = render(
      <CodeViewer
        code={make(20)}
        label="a.py"
        highlight={{ start: 8, end: 13 }}
        scrollKey="a"
      />,
    );
    const region = screen.getByRole("region", { name: "a.py" });
    expect(region).toHaveAttribute("tabindex", "0");
    expect(container.querySelectorAll("[data-line]")).toHaveLength(20);
    expect(container.querySelectorAll("[data-cited]")).toHaveLength(6);
    expect(screen.getByText(/Cited lines 8 to 13:/)).toBeInTheDocument();
    expect(await axeViolations(container)).toEqual([]);
  });

  it("scrolls to put the highlighted lines in view", () => {
    render(
      <CodeViewer
        code={make(200)}
        label="a.py"
        highlight={{ start: 100, end: 102 }}
        scrollKey="a#L100"
      />,
    );
    const top = screen.getByRole("region", { name: "a.py" }).scrollTop;
    expect(top).toBeGreaterThan(90 * LINE_HEIGHT - 700);
    expect(top).toBeLessThanOrEqual(99 * LINE_HEIGHT);
  });

  it("starts at the top without a highlight", () => {
    render(
      <CodeViewer
        code={make(200)}
        label="a.py"
        highlight={null}
        scrollKey="a"
      />,
    );
    expect(screen.getByRole("region", { name: "a.py" }).scrollTop).toBe(0);
  });

  it("draws only the lines near the view for a 5,000 line file, but keeps its full height", () => {
    const { container } = render(
      <CodeViewer
        code={make(5000)}
        label="big.py"
        highlight={null}
        scrollKey="big"
      />,
    );
    const drawn = container.querySelectorAll("[data-line]").length;
    expect(WINDOW_FROM).toBeLessThan(5000);
    expect(drawn).toBeGreaterThan(50);
    expect(drawn).toBeLessThan(300);
    expect(container.querySelector("code")).toHaveStyle({
      height: `${5000 * LINE_HEIGHT}px`,
    });
  });

  it("draws the lines around a highlight deep in a large file", async () => {
    const { container } = render(
      <CodeViewer
        code={make(5000)}
        label="big.py"
        highlight={{ start: 4000, end: 4002 }}
        scrollKey="big#L4000"
      />,
    );
    // The scroll event moves the window; jsdom does not send one, so send it.
    const region = screen.getByRole("region", { name: "big.py" });
    fireEvent.scroll(region);
    await waitFor(() =>
      expect(container.querySelector('[data-line="4000"]')).not.toBeNull(),
    );
    expect(container.querySelector('[data-line="4000"]')).toHaveAttribute(
      "data-cited",
      "true",
    );
    expect(container.querySelectorAll("[data-line]").length).toBeLessThan(300);
  });
});
