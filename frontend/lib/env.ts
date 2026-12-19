const DEV_API_URL = "http://localhost:8000";

/**
 * Base URL of the GitWise API, without a trailing slash.
 *
 * Next.js inlines `process.env.NEXT_PUBLIC_*` only when it is read by that exact name, so the
 * lookup below must stay a literal property access.
 */
export function apiBaseUrl(): string {
  const configured = process.env.NEXT_PUBLIC_API_URL?.trim();
  if (configured) return configured.replace(/\/+$/, "");
  if (process.env.NODE_ENV === "production") {
    throw new Error(
      "NEXT_PUBLIC_API_URL is not set. Copy frontend/.env.example to .env.local.",
    );
  }
  return DEV_API_URL;
}
