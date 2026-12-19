import { describe, expect, it } from "vitest";
import { parseRepoUrl } from "@/lib/repo-url";

describe("parseRepoUrl", () => {
  it.each([
    ["https://github.com/pallets/flask", "https://github.com/pallets/flask"],
    [
      "  https://github.com/pallets/flask  ",
      "https://github.com/pallets/flask",
    ],
    [
      "https://github.com/pallets/flask.git",
      "https://github.com/pallets/flask",
    ],
    ["https://github.com/pallets/flask/", "https://github.com/pallets/flask"],
    [
      "https://github.com/pallets/flask/tree/main/src",
      "https://github.com/pallets/flask",
    ],
    [
      "https://github.com/sindresorhus/got?tab=readme",
      "https://github.com/sindresorhus/got",
    ],
    ["https://github.com/a/b.c_d-e", "https://github.com/a/b.c_d-e"],
  ])("accepts and normalizes %s", (input, expected) => {
    expect(parseRepoUrl(input)).toEqual({ ok: true, url: expected });
  });

  it.each([
    ["", "Enter a GitHub repository URL."],
    ["   ", "Enter a GitHub repository URL."],
    [
      "github.com/pallets/flask",
      "Enter a full URL, like https://github.com/owner/repo.",
    ],
    ["http://github.com/pallets/flask", "The URL must start with https://."],
    [
      "https://gitlab.com/pallets/flask",
      "Only github.com repositories are supported.",
    ],
    [
      "https://github.com.evil.example/pallets/flask",
      "Only github.com repositories are supported.",
    ],
    [
      "https://user:pass@github.com/pallets/flask",
      "Only github.com repositories are supported.",
    ],
    [
      "https://github.com:8443/pallets/flask",
      "Only github.com repositories are supported.",
    ],
    [
      "https://github.com/pallets",
      "The URL must look like https://github.com/owner/repo.",
    ],
    [
      "https://github.com/",
      "The URL must look like https://github.com/owner/repo.",
    ],
    [
      "https://github.com/-bad/flask",
      "The owner or repository name is not valid.",
    ],
    [
      "https://github.com/pallets/..",
      "The URL must look like https://github.com/owner/repo.",
    ],
    [
      "https://github.com/pallets/fl%20ask",
      "The owner or repository name is not valid.",
    ],
  ])("rejects %j with a clear message", (input, message) => {
    expect(parseRepoUrl(input)).toEqual({ ok: false, message });
  });
});
