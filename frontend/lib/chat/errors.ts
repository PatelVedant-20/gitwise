import { ApiError } from "@/lib/api/error";
import { formatWait } from "@/lib/format";

export type ChatErrorKind =
  | "busy"
  | "unavailable"
  | "not_ready"
  | "rate_limited"
  | "not_found"
  | "invalid"
  | "interrupted"
  | "network"
  | "unknown";

export type ChatError = {
  kind: ChatErrorKind;
  code: string;
  /** Safe to show. Says what happened and what to do. */
  message: string;
  retryAfterSeconds?: number;
};

/** An `error` event from inside the stream, or a refusal before it opened. */
export function chatErrorFromCode(
  code: string,
  retryAfterSeconds?: number,
): ChatError {
  switch (code) {
    case "llm_rate_limited":
      return {
        kind: "busy",
        code,
        message:
          "The AI service is at its free-tier limit right now. Wait a minute and ask again.",
      };
    case "llm_unavailable":
      return {
        kind: "unavailable",
        code,
        message:
          "The AI assistant is not available right now. Try again in a moment.",
      };
    case "repo_not_ready":
      return {
        kind: "not_ready",
        code,
        message:
          "This repository is still being indexed. Chat opens when it finishes.",
      };
    case "rate_limited":
      return {
        kind: "rate_limited",
        code,
        retryAfterSeconds,
        message: retryAfterSeconds
          ? `You are asking too quickly. Try again in ${formatWait(retryAfterSeconds)}.`
          : "You are asking too quickly. Try again shortly.",
      };
    case "not_found":
      return {
        kind: "not_found",
        code,
        message: "That conversation or repository could not be found.",
      };
    case "validation_error":
    case "invalid_request":
      return {
        kind: "invalid",
        code,
        message:
          "That question could not be sent. Check its length and try again.",
      };
    default:
      return {
        kind: "unknown",
        code,
        message: "Something went wrong while answering. Try again.",
      };
  }
}

export function chatErrorFromApi(error: ApiError): ChatError {
  if (error.isNetwork) {
    return {
      kind: "network",
      code: error.code,
      message: "Could not reach GitWise. Check your connection and ask again.",
    };
  }
  if (error.status === 422) return chatErrorFromCode("validation_error");
  if (error.status === 409) return chatErrorFromCode("repo_not_ready");
  if (error.status === 404) return chatErrorFromCode("not_found");
  if (error.status === 429)
    return chatErrorFromCode("rate_limited", error.retryAfterSeconds);
  return chatErrorFromCode(error.code);
}

export const interruptedError: ChatError = {
  kind: "interrupted",
  code: "interrupted",
  message:
    "The connection dropped before the answer finished. Ask again to retry.",
};
