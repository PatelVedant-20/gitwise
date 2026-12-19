const REQUEST_ID_HEADER = "X-Request-ID";

type ApiErrorInit = {
  status: number;
  code: string;
  message: string;
  retryAfterSeconds?: number;
  requestId?: string;
};

/** The one error type the API layer throws. `message` is safe to show to a person. */
export class ApiError extends Error {
  readonly status: number;
  /** Stable machine code from the backend, such as `not_found` or `rate_limited`. */
  readonly code: string;
  /** Seconds to wait, from the Retry-After header of a 429. */
  readonly retryAfterSeconds?: number;
  readonly requestId?: string;

  constructor({
    status,
    code,
    message,
    retryAfterSeconds,
    requestId,
  }: ApiErrorInit) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.retryAfterSeconds = retryAfterSeconds;
    this.requestId = requestId;
  }

  get isUnauthorized(): boolean {
    return this.status === 401;
  }

  get isNotFound(): boolean {
    return this.status === 404;
  }

  get isRateLimited(): boolean {
    return this.status === 429;
  }

  /** The request never got an answer (offline, DNS, CORS, server down). */
  get isNetwork(): boolean {
    return this.status === 0;
  }
}

const GENERIC_MESSAGES: Record<number, string> = {
  400: "The request was not accepted.",
  401: "Your session has ended. Sign in again.",
  403: "You do not have access to this.",
  404: "That could not be found.",
  429: "Too many requests. Try again shortly.",
  502: "A service we depend on failed. Try again shortly.",
  503: "GitWise is temporarily unavailable. Try again shortly.",
};

function genericMessage(status: number): string {
  return GENERIC_MESSAGES[status] ?? "Something went wrong. Try again.";
}

function parseRetryAfter(value: string | null): number | undefined {
  if (value === null || !/^\d+$/.test(value.trim())) return undefined;
  return Number(value.trim());
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

/** Reads the backend's `{error: {code, message}}` body, falling back to a generic message. */
export async function errorFromResponse(response: Response): Promise<ApiError> {
  let code = `http_${response.status}`;
  let message = genericMessage(response.status);
  try {
    const body: unknown = await response.json();
    if (isRecord(body) && isRecord(body.error)) {
      if (typeof body.error.code === "string") code = body.error.code;
      if (typeof body.error.message === "string" && body.error.message) {
        message = body.error.message;
      }
    }
  } catch {
    // Not JSON (a proxy error page, for example): keep the generic message.
  }
  return new ApiError({
    status: response.status,
    code,
    message,
    retryAfterSeconds: parseRetryAfter(response.headers.get("Retry-After")),
    requestId: response.headers.get(REQUEST_ID_HEADER) ?? undefined,
  });
}

export function networkError(): ApiError {
  return new ApiError({
    status: 0,
    code: "network_error",
    message: "Could not reach GitWise. Check your connection and try again.",
  });
}

export function unexpectedResponse(status: number): ApiError {
  return new ApiError({
    status,
    code: "unexpected_response",
    message: "GitWise sent a response that could not be read. Try again.",
  });
}

/** A message for any thrown value, so screens never print a raw error object. */
export function describeError(error: unknown): string {
  return error instanceof ApiError
    ? error.message
    : "Something went wrong. Try again.";
}
