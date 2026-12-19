import { describe, expect, it } from "vitest";
import { describeSignInError } from "@/lib/auth/errors";
import { safeCallbackUrl, signInUrl } from "@/lib/auth/redirect";

describe("safeCallbackUrl", () => {
  it.each([
    ["/repos/3/chat?q=hi", "/repos/3/chat?q=hi"],
    ["/repos", "/repos"],
  ])("keeps the in-site path %s", (input, expected) => {
    expect(safeCallbackUrl(input)).toBe(expected);
  });

  it.each([
    "https://evil.example/repos",
    "//evil.example",
    "/\\evil.example",
    "javascript:alert(1)",
    "repos",
    "/ok\nSet-Cookie: x=1",
    "",
    undefined,
    null,
  ])("falls back to /repos for %j", (input) => {
    expect(safeCallbackUrl(input)).toBe("/repos");
  });

  it("uses the first value when the parameter is repeated", () => {
    expect(safeCallbackUrl(["/repos/1", "https://evil.example"])).toBe(
      "/repos/1",
    );
  });
});

describe("signInUrl", () => {
  it("encodes the page to return to", () => {
    expect(signInUrl("/repos/3/files?path=a&b")).toBe(
      "/signin?callbackUrl=%2Frepos%2F3%2Ffiles%3Fpath%3Da%26b",
    );
  });
});

describe("describeSignInError", () => {
  it("shows nothing when there is no error", () => {
    expect(describeSignInError(undefined)).toBeNull();
    expect(describeSignInError("")).toBeNull();
  });

  it("explains a declined or expired sign-in calmly", () => {
    expect(describeSignInError("AccessDenied")).toMatchObject({
      title: "Sign-in did not finish",
      tone: "bad",
    });
  });

  it("treats being signed out as information, not a failure", () => {
    expect(describeSignInError("SessionExpired")).toMatchObject({
      title: "You were signed out",
      tone: "info",
    });
    expect(describeSignInError("SessionRequired")?.tone).toBe("info");
  });

  it("gives unknown codes the default message and never echoes them", () => {
    const problem = describeSignInError("<script>alert(1)</script>");
    expect(problem?.message).toBe(
      "Something went wrong while signing in. Try again.",
    );
    expect(JSON.stringify(problem)).not.toContain("script");
  });

  it("does not treat object prototype names as codes", () => {
    expect(describeSignInError("constructor")?.title).toBe(
      "Sign-in did not finish",
    );
  });
});
