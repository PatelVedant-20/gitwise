import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Notice } from "@/components/ui/notice";
import { SectionLabel } from "@/components/ui/section-label";
import { SkipLink } from "@/components/ui/skip-link";
import { StatusDot } from "@/components/ui/status-dot";
import { axeViolations } from "../helpers/axe";

describe("Notice", () => {
  it("announces errors at once and other tones politely", () => {
    render(
      <>
        <Notice tone="bad" title="Sign-in did not finish">
          Try again.
        </Notice>
        <Notice tone="warn">Waiting for free-tier API quota.</Notice>
      </>,
    );
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Sign-in did not finish",
    );
    expect(screen.getByRole("status")).toHaveTextContent(
      "Waiting for free-tier API quota.",
    );
  });
});

describe("StatusDot", () => {
  it("always pairs the dot with text and hides the dot from assistive technology", () => {
    const { container } = render(<StatusDot tone="ok">Ready</StatusDot>);
    expect(screen.getByText("Ready")).toBeInTheDocument();
    expect(container.querySelector("[aria-hidden='true']")).toBeInTheDocument();
  });
});

describe("SkipLink", () => {
  it("is a link to the main landmark", () => {
    render(<SkipLink />);
    expect(
      screen.getByRole("link", { name: "Skip to main content" }),
    ).toHaveAttribute("href", "#main");
  });
});

describe("feedback primitives", () => {
  it("have no axe violations", async () => {
    const { container } = render(
      <div>
        <SkipLink />
        <main id="main">
          <h1>Page</h1>
          <SectionLabel>Summary</SectionLabel>
          <Notice tone="warn" title="Waiting">
            Embedding resumes automatically.
          </Notice>
          <Notice tone="bad">Something failed.</Notice>
          <StatusDot tone="warn">Embedding</StatusDot>
        </main>
      </div>,
    );
    expect(await axeViolations(container)).toEqual([]);
  });
});
