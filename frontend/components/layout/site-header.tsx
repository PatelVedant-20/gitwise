import { connection } from "next/server";
import { auth } from "@/auth";
import { Header } from "./header";

/** Reads the session on the server, so the header is right on the first paint. */
export async function SiteHeader() {
  // The session is per request, so opt out of prerendering before Auth.js touches randomness.
  await connection();
  const session = await auth();
  return <Header user={session ? { login: session.user.login } : null} />;
}
