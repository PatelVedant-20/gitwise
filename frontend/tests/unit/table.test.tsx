import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Table, Td, Th } from "@/components/ui/table";
import { axeViolations } from "../helpers/axe";

function Sample() {
  return (
    <Table caption="Repositories">
      <thead>
        <tr>
          <Th>Repository</Th>
          <Th numeric>Files</Th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <Th scope="row">example/sample</Th>
          <Td numeric>14</Td>
        </tr>
      </tbody>
    </Table>
  );
}

describe("Table", () => {
  it("is a real table with a caption, column and row headers", () => {
    render(<Sample />);
    const table = screen.getByRole("table", { name: "Repositories" });
    expect(
      within(table).getByRole("columnheader", { name: "Files" }),
    ).toHaveAttribute("scope", "col");
    expect(
      within(table).getByRole("rowheader", { name: "example/sample" }),
    ).toHaveAttribute("scope", "row");
  });

  it("right-aligns numeric cells", () => {
    render(<Sample />);
    expect(screen.getByRole("cell", { name: "14" })).toHaveClass("text-right");
    expect(screen.getByRole("columnheader", { name: "Files" })).toHaveClass(
      "text-right",
    );
  });

  it("wraps the table in a focusable, labelled scroll region", () => {
    render(<Sample />);
    const region = screen.getByRole("region", { name: "Repositories" });
    expect(region).toHaveAttribute("tabindex", "0");
  });

  it("has no axe violations", async () => {
    const { container } = render(<Sample />);
    expect(await axeViolations(container)).toEqual([]);
  });
});
