import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { Button, LinkButton } from "@/components/ui/button";
import { axeViolations } from "../helpers/axe";

describe("Button", () => {
  it("runs onClick and defaults to type=button", async () => {
    const onClick = vi.fn();
    render(<Button onClick={onClick}>Analyze</Button>);
    const button = screen.getByRole("button", { name: "Analyze" });
    expect(button).toHaveAttribute("type", "button");
    await userEvent.click(button);
    expect(onClick).toHaveBeenCalledOnce();
  });

  it("works with the keyboard", async () => {
    const onClick = vi.fn();
    render(<Button onClick={onClick}>Send</Button>);
    await userEvent.tab();
    expect(screen.getByRole("button", { name: "Send" })).toHaveFocus();
    await userEvent.keyboard("{Enter}");
    await userEvent.keyboard(" ");
    expect(onClick).toHaveBeenCalledTimes(2);
  });

  it("shows text while pending, stays focusable and ignores clicks", async () => {
    const onClick = vi.fn();
    render(
      <Button pending pendingLabel="Sending…" onClick={onClick}>
        Send
      </Button>,
    );
    const button = screen.getByRole("button", { name: "Sending…" });
    expect(button).toHaveAttribute("aria-disabled", "true");
    expect(button).not.toBeDisabled();
    await userEvent.click(button);
    expect(onClick).not.toHaveBeenCalled();
  });

  it("renders a link that looks like a button", () => {
    render(
      <LinkButton href="/signin" variant="secondary">
        Sign in with GitHub
      </LinkButton>,
    );
    expect(
      screen.getByRole("link", { name: "Sign in with GitHub" }),
    ).toHaveAttribute("href", "/signin");
  });

  it("has no axe violations", async () => {
    const { container } = render(
      <div>
        <Button>Primary</Button>
        <Button variant="secondary" size="form">
          Secondary
        </Button>
        <Button pending pendingLabel="Working…">
          Go
        </Button>
        <LinkButton href="/repos">Repositories</LinkButton>
      </div>,
    );
    expect(await axeViolations(container)).toEqual([]);
  });
});
