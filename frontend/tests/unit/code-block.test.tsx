import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { CodeBlock } from "@/components/ui/code-block";
import { axeViolations } from "../helpers/axe";

const code = [
  "from decimal import Decimal",
  "",
  "def order_total(order):",
  "    return 1",
  "# end",
].join("\n");

describe("CodeBlock", () => {
  it("renders one row per line and hides line numbers from assistive technology", () => {
    const { container } = render(
      <CodeBlock code={code} label="app/service.py" />,
    );
    const numbers = container.querySelectorAll("[aria-hidden='true']");
    expect([...numbers].map((n) => n.textContent)).toEqual([
      "1",
      "2",
      "3",
      "4",
      "5",
    ]);
  });

  it("starts numbering at startLine", () => {
    const { container } = render(
      <CodeBlock code={"a\nb"} label="x" startLine={8} />,
    );
    const numbers = container.querySelectorAll("[aria-hidden='true']");
    expect([...numbers].map((n) => n.textContent)).toEqual(["8", "9"]);
  });

  it("marks the cited range and announces it once", () => {
    const { container } = render(
      <CodeBlock
        code={code}
        label="app/service.py"
        highlight={{ start: 3, end: 4 }}
      />,
    );
    expect(container.querySelectorAll("[data-cited]")).toHaveLength(2);
    expect(screen.getAllByText(/Cited lines 3 to 4:/)).toHaveLength(1);
  });

  it("describes a single cited line as a line, not a range", () => {
    render(
      <CodeBlock code={code} label="x" highlight={{ start: 2, end: 2 }} />,
    );
    expect(
      screen.getByText("Cited line 2:", { exact: false }),
    ).toBeInTheDocument();
  });

  it("is a focusable labelled region so keyboard users can scroll it", () => {
    render(<CodeBlock code={code} label="app/service.py" />);
    const region = screen.getByRole("region", { name: "app/service.py" });
    expect(region).toHaveAttribute("tabindex", "0");
  });

  it("has no axe violations", async () => {
    const { container } = render(
      <CodeBlock
        code={code}
        label="app/service.py"
        highlight={{ start: 3, end: 4 }}
      />,
    );
    expect(await axeViolations(container)).toEqual([]);
  });
});
