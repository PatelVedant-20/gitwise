import type { DefaultSession } from "next-auth";

declare module "next-auth" {
  interface Session {
    /** Short-lived token for the API. Held in memory by the browser, never stored. */
    accessToken: string;
    /** When `accessToken` stops working, in milliseconds since the epoch. */
    accessTokenExpires: number;
    user: { login: string } & DefaultSession["user"];
  }
}
