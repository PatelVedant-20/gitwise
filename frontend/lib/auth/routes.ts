import { safeCallbackUrl, signInUrl } from "./redirect";

/**
 * Where a request should be redirected before any page renders, or null to let it through.
 * Signed-in people skip the landing and sign-in pages; signed-out people cannot see /repos.
 */
export function redirectFor(
  pathname: string,
  search: string,
  signedIn: boolean,
): string | null {
  if (signedIn) {
    if (pathname === "/") return "/repos";
    if (pathname === "/signin") {
      return safeCallbackUrl(new URLSearchParams(search).get("callbackUrl"));
    }
    return null;
  }
  if (pathname === "/repos" || pathname.startsWith("/repos/")) {
    return signInUrl(pathname + search);
  }
  return null;
}
