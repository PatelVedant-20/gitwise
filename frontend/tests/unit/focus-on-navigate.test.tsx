import { act, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FocusOnNavigate } from "@/components/layout/focus-on-navigate";

let pathname = "/repos";
vi.mock("next/navigation", () => ({ usePathname: () => pathname }));

function Page({ withHeading = true }: { withHeading?: boolean }) {
  return (
    <>
      <main id="main" tabIndex={-1}>
        {withHeading ? <h1>Chat</h1> : null}
      </main>
      <FocusOnNavigate />
    </>
  );
}

beforeEach(() => {
  pathname = "/repos";
  vi.useFakeTimers();
});
afterEach(() => vi.useRealTimers());

describe("FocusOnNavigate", () => {
  it("leaves focus alone on the first load", () => {
    render(<Page />);
    expect(document.body).toHaveFocus();
  });

  it("moves focus to the main heading after the path changes", () => {
    const { rerender } = render(<Page />);
    pathname = "/repos/3/chat";
    rerender(<Page />);
    const heading = document.querySelector("h1");
    expect(heading).toHaveFocus();
    expect(heading).toHaveAttribute("tabindex", "-1");
  });

  it("waits for a heading that streams in later", async () => {
    const { rerender } = render(<Page withHeading={false} />);
    pathname = "/repos/3/chat";
    rerender(<Page withHeading={false} />);
    expect(document.body).toHaveFocus();

    await act(async () => {
      const heading = document.createElement("h1");
      heading.textContent = "Chat";
      document.getElementById("main")?.append(heading);
      await Promise.resolve();
    });
    expect(document.querySelector("h1")).toHaveFocus();
  });

  it("falls back to the main region if no heading ever arrives", () => {
    const { rerender } = render(<Page withHeading={false} />);
    pathname = "/repos/3/chat";
    rerender(<Page withHeading={false} />);
    act(() => {
      vi.advanceTimersByTime(3100);
    });
    expect(document.getElementById("main")).toHaveFocus();
  });
});
