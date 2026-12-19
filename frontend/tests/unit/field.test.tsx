import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Field } from "@/components/ui/field";
import { axeViolations } from "../helpers/axe";

describe("Field", () => {
  it("links the label, hint and error to the input", () => {
    render(
      <Field
        label="Repository URL"
        hint="Public repositories only"
        error="Not a GitHub URL"
      />,
    );
    const input = screen.getByLabelText("Repository URL");
    expect(input).toHaveAttribute("aria-invalid", "true");
    const description = input.getAttribute("aria-describedby") ?? "";
    expect(description.split(" ")).toHaveLength(2);
    expect(screen.getByRole("alert")).toHaveTextContent("Not a GitHub URL");
    expect(
      document.getElementById(description.split(" ")[0]),
    ).toHaveTextContent("Public repositories only");
  });

  it("omits aria attributes when there is nothing to describe", () => {
    render(<Field label="Search files" />);
    const input = screen.getByLabelText("Search files");
    expect(input).not.toHaveAttribute("aria-describedby");
    expect(input).not.toHaveAttribute("aria-invalid");
  });

  it("keeps a hidden label available to assistive technology", () => {
    render(
      <Field
        label="Ask about this repo"
        labelHidden
        placeholder="Ask about this repo"
      />,
    );
    expect(
      screen.getByRole("textbox", { name: "Ask about this repo" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Ask about this repo", { selector: "label" }),
    ).toHaveClass("sr-only");
  });

  it("has no axe violations in plain and error states", async () => {
    const { container } = render(
      <form>
        <Field label="Repository URL" hint="Public only" mono />
        <Field label="Other URL" error="Something is wrong" />
      </form>,
    );
    expect(await axeViolations(container)).toEqual([]);
  });
});
