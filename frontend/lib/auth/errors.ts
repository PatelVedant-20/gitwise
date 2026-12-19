export type SignInProblem = {
  title: string;
  message: string;
  tone: "bad" | "info";
};

const TITLE = "Sign-in did not finish";

/** What the sign-in page shows for each `?error=` code Auth.js or GitWise can set. */
const PROBLEMS: Record<string, SignInProblem> = {
  AccessDenied: {
    title: TITLE,
    message:
      "GitHub did not confirm the request. Access may have been declined, or the page expired. Nothing was changed on your account.",
    tone: "bad",
  },
  OAuthCallbackError: {
    title: TITLE,
    message:
      "GitHub did not confirm the request. Access may have been declined, or the page expired. Nothing was changed on your account.",
    tone: "bad",
  },
  OAuthSignin: {
    title: TITLE,
    message:
      "GitWise could not start the sign-in with GitHub. Try again in a moment.",
    tone: "bad",
  },
  Callback: {
    title: TITLE,
    message: "The sign-in could not be completed. Try again from this page.",
    tone: "bad",
  },
  OAuthAccountNotLinked: {
    title: TITLE,
    message:
      "This GitHub account could not be connected to a GitWise account. Try again.",
    tone: "bad",
  },
  Configuration: {
    title: "Sign-in is not available",
    message:
      "Sign-in is not set up correctly on this server. Nothing is wrong with your account. Try again later.",
    tone: "bad",
  },
  Verification: {
    title: TITLE,
    message: "The sign-in link expired or was already used. Start again below.",
    tone: "bad",
  },
  SessionRequired: {
    title: "Sign in to continue",
    message: "That page needs you to be signed in.",
    tone: "info",
  },
  SessionExpired: {
    title: "You were signed out",
    message:
      "Your session ended, so GitWise signed you out. Sign in again to continue.",
    tone: "info",
  },
  Default: {
    title: TITLE,
    message: "Something went wrong while signing in. Try again.",
    tone: "bad",
  },
};

/** Returns null when there is no error to show. Unknown codes get the calm default. */
export function describeSignInError(
  code: string | string[] | null | undefined,
): SignInProblem | null {
  const value = Array.isArray(code) ? code[0] : code;
  if (!value) return null;
  return Object.hasOwn(PROBLEMS, value) ? PROBLEMS[value] : PROBLEMS.Default;
}
