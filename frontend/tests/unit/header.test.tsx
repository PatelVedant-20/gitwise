import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Header, HeaderFallback } from "@/components/layout/header";
import { axeViolations } from "../helpers/axe";

let pathname = "/";
vi.mock("next/navigation", () => ({ usePathname: () => pathname }));
vi.mock("next-auth/react", () => ({ signOut: vi.fn(), getSession: vi.fn() }));

beforeEach(() => {
  pathname = "/";
});

const user = { login: "octocat" };

describe("Header logo link", () => {
  it("is one link named GitWise home, going to / when signed out", () => {
    render(<Header user={null} />);
    const links = screen.getAllByRole("link", { name: "GitWise home" });
    expect(links).toHaveLength(1);
    expect(links[0]).toHaveAttribute("href", "/");
  });

  it("goes to /repos when signed in", () => {
    render(<Header user={user} />);
    expect(screen.getByRole("link", { name: "GitWise home" })).toHaveAttribute(
      "href",
      "/repos",
    );
  });

  it("shows the logo at 32x32 as a decorative image, with the wordmark as text", () => {
    const { container } = render(<Header user={null} />);
    const logo = container.querySelector("img");
    expect(logo).toHaveAttribute("alt", "");
    expect(logo).toHaveAttribute("width", "32");
    expect(logo).toHaveAttribute("height", "32");
    expect(logo?.getAttribute("src")).toContain("logo.png");
    expect(
      within(screen.getByRole("link", { name: "GitWise home" })).getByText(
        "GitWise",
      ),
    ).toBeVisible();
  });

  it("is also present, with the same name, while the session loads", () => {
    render(<HeaderFallback />);
    expect(screen.getByRole("link", { name: "GitWise home" })).toHaveAttribute(
      "href",
      "/",
    );
  });
});

describe("Header navigation", () => {
  it("offers Sign in with GitHub to a visitor", () => {
    render(<Header user={null} />);
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(
      within(nav).getByRole("link", { name: "Sign in with GitHub" }),
    ).toHaveAttribute("href", "/signin");
  });

  it("shows only Back to home on the sign-in page", () => {
    pathname = "/signin";
    render(<Header user={null} />);
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).getAllByRole("link")).toHaveLength(1);
    expect(
      within(nav).getByRole("link", { name: "Back to home" }),
    ).toHaveAttribute("href", "/");
  });

  it("shows Repositories and the person when signed in, marking the current page", () => {
    pathname = "/repos/3/chat";
    render(<Header user={user} />);
    expect(screen.getByRole("link", { name: "Repositories" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByRole("button", { name: /octocat/ })).toBeInTheDocument();
  });

  it("does not mark Repositories current on other pages", () => {
    render(<Header user={user} />);
    expect(
      screen.getByRole("link", { name: "Repositories" }),
    ).not.toHaveAttribute("aria-current");
  });
});

describe("User menu", () => {
  it("opens with Enter, offers Sign out, and closes with Escape, returning focus", async () => {
    render(<Header user={user} />);
    const trigger = screen.getByRole("button", { name: /octocat/ });
    expect(trigger).toHaveAttribute("aria-expanded", "false");

    trigger.focus();
    await userEvent.keyboard("{Enter}");
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    expect(
      screen.getByRole("button", { name: "Sign out" }),
    ).toBeInTheDocument();

    await userEvent.keyboard("{Escape}");
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(
      screen.queryByRole("button", { name: "Sign out" }),
    ).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it("closes when focus moves out of it, and when something else is clicked", async () => {
    render(
      <>
        <Header user={user} />
        <button type="button">Elsewhere</button>
      </>,
    );
    const trigger = screen.getByRole("button", { name: /octocat/ });
    await userEvent.click(trigger);
    expect(
      screen.getByRole("button", { name: "Sign out" }),
    ).toBeInTheDocument();
    await userEvent.tab(); // into the panel
    await userEvent.tab(); // out of it, to the next control
    expect(trigger).toHaveAttribute("aria-expanded", "false");

    await userEvent.click(trigger);
    await userEvent.click(screen.getByRole("button", { name: "Elsewhere" }));
    expect(trigger).toHaveAttribute("aria-expanded", "false");
  });
});

describe("Header accessibility", () => {
  it.each([
    ["signed out", null, "/"],
    ["on the sign-in page", null, "/signin"],
    ["signed in", user, "/repos"],
  ])("has no axe violations %s", async (_label, who, path) => {
    pathname = path;
    const { container } = render(<Header user={who} />);
    expect(await axeViolations(container)).toEqual([]);
  });

  it("has no axe violations with the menu open", async () => {
    const { container } = render(<Header user={user} />);
    await userEvent.click(screen.getByRole("button", { name: /octocat/ }));
    expect(await axeViolations(container)).toEqual([]);
  });
});
