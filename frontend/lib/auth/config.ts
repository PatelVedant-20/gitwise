import type { NextAuthConfig } from "next-auth";
import GitHub from "next-auth/providers/github";
import {
  decodeSessionToken,
  encodeSessionToken,
  mintAccessToken,
  SESSION_MAX_AGE_SECONDS,
  SESSION_UPDATE_AGE_SECONDS,
} from "@/lib/auth/session-token";

function authSecret(): string {
  const secret = process.env.AUTH_SECRET;
  if (!secret)
    throw new Error(
      "AUTH_SECRET is not set. Copy frontend/.env.example to .env.local.",
    );
  return secret;
}

export const authConfig: NextAuthConfig = {
  providers: [
    GitHub({
      // No scope asks GitHub for public information only: the profile and public repositories.
      authorization: { params: { scope: "" } },
    }),
  ],
  session: {
    strategy: "jwt",
    maxAge: SESSION_MAX_AGE_SECONDS,
    updateAge: SESSION_UPDATE_AGE_SECONDS,
  },
  jwt: { encode: encodeSessionToken, decode: decodeSessionToken },
  pages: { signIn: "/signin", error: "/signin" },
  callbacks: {
    // Runs at sign-in with the GitHub profile. Only identity is kept: the GitHub access
    // token is never put in the session.
    jwt({ token, profile }) {
      if (profile) {
        token.sub = String(profile.id);
        token.login = String(profile.login);
        token.avatar_url =
          typeof profile.avatar_url === "string" ? profile.avatar_url : null;
      }
      return token;
    },
    // Runs whenever the browser asks for the session, which is also how it refreshes.
    async session({ session, token }) {
      const login = typeof token.login === "string" ? token.login : "";
      const avatar =
        typeof token.avatar_url === "string" ? token.avatar_url : null;
      const access = await mintAccessToken(
        { sub: String(token.sub), login, avatar_url: avatar },
        authSecret(),
      );
      session.accessToken = access.token;
      session.accessTokenExpires = access.expiresAt;
      session.user = { ...session.user, login, name: login, image: avatar };
      return session;
    },
  },
};
