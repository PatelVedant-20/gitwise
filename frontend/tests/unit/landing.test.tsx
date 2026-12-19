import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import Home from "@/app/page";
import { ExamplePanel } from "@/components/landing/example-panel";
import { HowItWorks } from "@/components/landing/how-it-works";
import { axeViolations } from "../helpers/axe";

describe("Landing page", () => {
  it("has one h1 and a single primary call to action that goes to sign-in", () => {
    render(<Home />);
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    const cta = screen.getByRole("link", { name: "Sign in to get started" });
    expect(cta).toHaveAttribute("href", "/signin");
    expect(cta.className).toContain("bg-ink");
    expect(
      screen.getByText("Free to use. Public repositories only."),
    ).toBeInTheDocument();
  });

  it("has no repository field, so the address is only asked for on the dashboard", () => {
    render(<Home />);
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Analyze" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByText(/Private repositories are not supported/),
    ).not.toBeInTheDocument();
  });

  it("has no axe violations", async () => {
    const { container } = render(<Home />);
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
