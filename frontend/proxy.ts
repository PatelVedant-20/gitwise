import { NextResponse } from "next/server";
import { auth } from "@/auth";
import { signInUrl } from "@/lib/auth/redirect";

/** Pages under /repos need a session. Visitors without one are sent to sign in, then back. */
export const proxy = auth((request) => {
  if (request.auth) return NextResponse.next();
  const returnTo = request.nextUrl.pathname + request.nextUrl.search;
  return NextResponse.redirect(
    new URL(signInUrl(returnTo), request.nextUrl.origin),
  );
});

export const config = { matcher: ["/repos", "/repos/:path*"] };
