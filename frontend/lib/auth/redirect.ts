export const DEFAULT_AFTER_SIGN_IN = "/repos";

/**
 * Where to go after signing in. Only a path inside this site is accepted, so a crafted
 * `callbackUrl` cannot send someone to another origin.
 */
export function safeCallbackUrl(
  value: string | string[] | null | undefined,
): string {
  const candidate = Array.isArray(value) ? value[0] : value;
  if (!candidate || !candidate.startsWith("/") || candidate.startsWith("//")) {
    return DEFAULT_AFTER_SIGN_IN;
  }
  if (candidate.includes("\\") || /[\u0000-\u001f]/.test(candidate))
    return DEFAULT_AFTER_SIGN_IN;
  return candidate;
}

export function signInUrl(returnTo: string): string {
  return `/signin?callbackUrl=${encodeURIComponent(returnTo)}`;
}
