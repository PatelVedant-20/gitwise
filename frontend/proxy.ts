import { NextResponse } from "next/server";
import { auth } from "@/auth";
import { redirectFor } from "@/lib/auth/routes";

/** Runs before pages render, so redirects are immediate and nothing flashes. */
export const proxy = auth((request) => {
  const { pathname, search, origin } = request.nextUrl;
  const target = redirectFor(pathname, search, Boolean(request.auth));
  return target
    ? NextResponse.redirect(new URL(target, origin))
    : NextResponse.next();
});

export const config = { matcher: ["/", "/signin", "/repos", "/repos/:path*"] };
