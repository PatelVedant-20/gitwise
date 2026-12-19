import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AnalyzeForm } from "@/components/landing/analyze-form";
import { ExamplePanel } from "@/components/landing/example-panel";
import { HowItWorks } from "@/components/landing/how-it-works";
import { axeViolations } from "../helpers/axe";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

beforeEach(() => push.mockReset());

describe("AnalyzeForm", () => {
  it("labels the field for assistive technology and keeps the placeholder as an example", () => {
    render(<AnalyzeForm />);
    const field = screen.getByRole("textbox", {
      name: "GitHub repository URL",
    });
    expect(field).toHaveAttribute(
      "placeholder",
      "https://github.com/owner/repo",
    );
    expect(
      screen.getByText("Free to use. Private repositories are not supported."),
    ).toBeInTheDocument();
  });

  it("sends a valid address to sign-in, which then returns to the dashboard to add it", async () => {
    render(<AnalyzeForm />);
    await userEvent.type(
      screen.getByRole("textbox"),
      "https://github.com/pallets/flask.git{Enter}",
    );
    expect(push).toHaveBeenCalledWith(
      "/signin?callbackUrl=%2Frepos%3Fadd%3Dhttps%253A%252F%252Fgithub.com%252Fpallets%252Fflask",
    );
  });

  it("shows a linked, announced error and puts focus back in the field", async () => {
    render(<AnalyzeForm />);
    await userEvent.type(screen.getByRole("textbox"), "https://gitlab.com/a/b");
    await userEvent.click(screen.getByRole("button", { name: "Analyze" }));
    const field = screen.getByRole("textbox");
    expect(push).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Only github.com repositories are supported.",
    );
    expect(field).toHaveAttribute("aria-invalid", "true");
    expect(field).toHaveAccessibleDescription(
      "Only github.com repositories are supported.",
    );
    expect(field).toHaveFocus();
  });

  it("clears the error once the address is valid", async () => {
    render(<AnalyzeForm />);
    await userEvent.click(screen.getByRole("button", { name: "Analyze" }));
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Enter a GitHub repository URL.",
    );
    await userEvent.type(
      screen.getByRole("textbox"),
      "https://github.com/a/b{Enter}",
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("has no axe violations, with or without an error", async () => {
    const { container } = render(<AnalyzeForm />);
    expect(await axeViolations(container)).toEqual([]);
    await userEvent.click(screen.getByRole("button", { name: "Analyze" }));
    expect(await axeViolations(container)).toEqual([]);
  });
});

describe("ExamplePanel", () => {
  it("shows the example and its verification line", () => {
    render(<ExamplePanel />);
    expect(
      screen.getByRole("region", { name: "Example answer" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("How is an order total calculated?"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("2 citations verified against retrieved code"),
    ).toBeInTheDocument();
  });

  it("marks lines 8 to 13 as cited in the code", () => {
    const { container } = render(<ExamplePanel />);
    expect(container.querySelectorAll("[data-cited]")).toHaveLength(6);
    expect(
      screen.getByText("Cited lines 8 to 13:", { exact: false }),
    ).toBeInTheDocument();
  });

  it("has no axe violations", async () => {
    const { container } = render(<ExamplePanel />);
    expect(await axeViolations(container)).toEqual([]);
  });
});

describe("HowItWorks", () => {
  it("is a numbered list of three steps under its own heading", () => {
    render(<HowItWorks />);
    expect(
      screen.getByRole("heading", { level: 2, name: "How it works" }),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("listitem")).toHaveLength(3);
    expect(
      screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent),
    ).toEqual([
      "Import the repository",
      "Ask in plain language",
      "Check the references",
    ]);
  });

  it("has no axe violations", async () => {
    const { container } = render(<HowItWorks />);
    expect(await axeViolations(container)).toEqual([]);
  });
});
