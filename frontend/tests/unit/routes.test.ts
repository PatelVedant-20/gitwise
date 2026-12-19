import { describe, expect, it } from "vitest";
import { redirectFor } from "@/lib/auth/routes";

describe("redirectFor", () => {
  it("sends a signed-out visitor from /repos to sign-in, remembering the page", () => {
    expect(redirectFor("/repos", "", false)).toBe(
      "/signin?callbackUrl=%2Frepos",
    );
    expect(redirectFor("/repos/3/files", "?path=a.py", false)).toBe(
      "/signin?callbackUrl=%2Frepos%2F3%2Ffiles%3Fpath%3Da.py",
    );
  });

  it("lets a signed-out visitor see the public pages", () => {
    for (const path of ["/", "/signin", "/reposx", "/about"]) {
      expect(redirectFor(path, "", false)).toBeNull();
    }
  });

  it("sends a signed-in person from the landing page to their repositories", () => {
    expect(redirectFor("/", "", true)).toBe("/repos");
  });

  it("sends a signed-in person away from sign-in, back to where they were going", () => {
    expect(redirectFor("/signin", "?callbackUrl=%2Frepos%2F3", true)).toBe(
      "/repos/3",
    );
    expect(redirectFor("/signin", "", true)).toBe("/repos");
  });

  it("never follows a callback to another site", () => {
    expect(
      redirectFor("/signin", "?callbackUrl=https%3A%2F%2Fevil.example", true),
    ).toBe("/repos");
    expect(
      redirectFor("/signin", "?callbackUrl=%2F%2Fevil.example", true),
    ).toBe("/repos");
  });

  it("leaves signed-in requests for other pages alone", () => {
    expect(redirectFor("/repos/3", "", true)).toBeNull();
  });
});

describe("redirectFor after a plain sign-in", () => {
  it("goes to /repos when there is no callback", () => {
    expect(redirectFor("/signin", "", true)).toBe("/repos");
    expect(redirectFor("/signin", "?error=AccessDenied", true)).toBe("/repos");
  });
});
