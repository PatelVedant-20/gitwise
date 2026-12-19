import type { Metadata } from "next";
import { Suspense } from "react";
import { signIn } from "@/auth";
import { Container } from "@/components/layout/container";
import { PermissionList, SignInView } from "@/components/auth/sign-in-view";
import { describeSignInError } from "@/lib/auth/errors";
import { DEFAULT_AFTER_SIGN_IN, safeCallbackUrl } from "@/lib/auth/redirect";

export const metadata: Metadata = { title: "Sign in · GitWise" };

async function startSignIn(returnTo: string) {
  "use server";
  await signIn("github", { redirectTo: returnTo });
}

/** Reads the query string and the session, which are only known per request. */
async function SignInContent({
  searchParams,
}: {
  searchParams: PageProps<"/signin">["searchParams"];
}) {
  const query = await searchParams;
  const returnTo = safeCallbackUrl(query.callbackUrl);
  return (
    <SignInView
      problem={describeSignInError(query.error)}
      action={startSignIn.bind(null, returnTo)}
    />
  );
}

export default function SignInPage({ searchParams }: PageProps<"/signin">) {
  return (
    <Container className="grid gap-16 py-16 sm:py-20 md:grid-cols-2">
      <div>
        <h1 className="font-heading text-hero">Sign in to GitWise</h1>
        <p className="mt-6 max-w-md text-lg text-muted">
          Your repositories, chats and quota are tied to your GitHub account.
          There is no separate password.
        </p>
        <Suspense
          fallback={
            <SignInView
              problem={null}
              action={startSignIn.bind(null, DEFAULT_AFTER_SIGN_IN)}
            />
          }
        >
          <SignInContent searchParams={searchParams} />
        </Suspense>
        <p className="mt-4 max-w-md text-sm text-muted">
          You will be sent to github.com to approve access, then returned here.
          New accounts are created on first sign-in.
        </p>
      </div>
      <PermissionList />
    </Container>
  );
}
