import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { PermissionList, SignInView } from "@/components/auth/sign-in-view";
import { SignOutButton } from "@/components/auth/sign-out-button";
import { describeSignInError } from "@/lib/auth/errors";
import { axeViolations } from "../helpers/axe";

const signOut = vi.fn();
vi.mock("next-auth/react", () => ({
  signOut: (o: unknown) => signOut(o),
  getSession: vi.fn(),
}));

beforeEach(() => signOut.mockReset());

describe("SignInView", () => {
  it("offers one button with plain text and no alert when there is no error", () => {
    render(<SignInView problem={null} action={async () => undefined} />);
    expect(
      screen.getByRole("button", { name: "Continue with GitHub" }),
    ).toHaveAttribute("type", "submit");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("shows the error as an alert with its title", () => {
    render(
      <SignInView
        problem={describeSignInError("AccessDenied")}
        action={async () => undefined}
      />,
    );
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Sign-in did not finish");
    expect(alert).toHaveTextContent(/Nothing was changed on your account/);
  });

  it("announces a signed-out notice politely, not as an error", () => {
    render(
      <SignInView
        problem={describeSignInError("SessionExpired")}
        action={async () => undefined}
      />,
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("You were signed out");
  });

  it("is reachable and usable by keyboard alone", async () => {
    render(<SignInView problem={null} action={async () => undefined} />);
    await userEvent.tab();
    expect(
      screen.getByRole("button", { name: "Continue with GitHub" }),
    ).toHaveFocus();
  });

  it("has no axe violations in either variant", async () => {
    const plain = render(
      <SignInView problem={null} action={async () => undefined} />,
    );
    expect(await axeViolations(plain.container)).toEqual([]);
    plain.unmount();
    const failed = render(
      <SignInView
        problem={describeSignInError("Default")}
        action={async () => undefined}
      />,
    );
    expect(await axeViolations(failed.container)).toEqual([]);
  });
});

describe("PermissionList", () => {
  it("says what is requested and what is not, in words", () => {
    render(<PermissionList />);
    expect(
      screen.getByRole("heading", { level: 2, name: "What GitWise asks for" }),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("listitem")).toHaveLength(4);
    expect(screen.getAllByText(/^Requested:/)).toHaveLength(2);
    expect(
      screen.getByText("Not requested: Private repositories"),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "Not requested: Permission to write or change anything on GitHub",
      ),
    ).toBeInTheDocument();
  });

  it("has no axe violations", async () => {
    const { container } = render(<PermissionList />);
    expect(await axeViolations(container)).toEqual([]);
  });
});

describe("SignOutButton", () => {
  it("signs out and returns to the landing page, showing progress as text", async () => {
    let finish: () => void = () => undefined;
    signOut.mockReturnValue(new Promise<void>((done) => (finish = done)));
    render(<SignOutButton />);
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(signOut).toHaveBeenCalledWith({ redirectTo: "/" });
    expect(
      screen.getByRole("button", { name: "Signing out…" }),
    ).toHaveAttribute("aria-disabled", "true");
    finish();
  });

  it("has no axe violations", async () => {
    const { container } = render(<SignOutButton />);
    expect(await axeViolations(container)).toEqual([]);
  });
});
