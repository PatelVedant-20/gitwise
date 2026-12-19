import { describe, expect, it } from "vitest";
import { ApiError, describeError, errorFromResponse } from "@/lib/api/error";
import { errorBody, reply } from "../helpers/fetch";

describe("errorFromResponse", () => {
  it("reads the backend error envelope", async () => {
    const error = await errorFromResponse(
      reply({
        status: 404,
        body: errorBody("not_found", "Repository not found."),
        headers: { "X-Request-ID": "abc123" },
      }),
    );
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({
      status: 404,
      code: "not_found",
      message: "Repository not found.",
      requestId: "abc123",
    });
    expect(error.isNotFound).toBe(true);
  });

  it("exposes Retry-After seconds on a 429", async () => {
    const error = await errorFromResponse(
      reply({
        status: 429,
        body: errorBody(
          "rate_limited",
          "Too many requests. Try again in 17 seconds.",
        ),
        headers: { "Retry-After": "17" },
      }),
    );
    expect(error.isRateLimited).toBe(true);
    expect(error.retryAfterSeconds).toBe(17);
  });

  it("ignores a Retry-After that is not a number of seconds", async () => {
    const error = await errorFromResponse(
      reply({
        status: 429,
        body: errorBody("rate_limited", "Slow down."),
        headers: { "Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT" },
      }),
    );
    expect(error.retryAfterSeconds).toBeUndefined();
  });

  it("falls back to a calm generic message when the body is not the envelope", async () => {
    const html = await errorFromResponse(
      reply({ status: 502, raw: "<html>Bad gateway</html>" }),
    );
    expect(html).toMatchObject({ status: 502, code: "http_502" });
    expect(html.message).not.toContain("<html>");

    const detail = await errorFromResponse(
      reply({ status: 404, body: { detail: "Not Found" } }),
    );
    expect(detail).toMatchObject({
      code: "http_404",
      message: "That could not be found.",
    });
  });
});

describe("describeError", () => {
  it("shows an ApiError message and hides anything else", () => {
    expect(
      describeError(
        new ApiError({ status: 422, code: "x", message: "Enter a URL." }),
      ),
    ).toBe("Enter a URL.");
    expect(
      describeError(new TypeError("Cannot read properties of undefined")),
    ).toBe("Something went wrong. Try again.");
    expect(describeError({ weird: true })).toBe(
      "Something went wrong. Try again.",
    );
  });
});
