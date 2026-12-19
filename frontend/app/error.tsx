"use client";

import { Container } from "@/components/layout/container";
import { Button } from "@/components/ui/button";

/** Catches an unexpected error in a page. The cause is never shown, only a reference. */
export default function ErrorPage({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <Container className="py-20">
      <title>Something went wrong · GitWise</title>
      <h1 className="font-heading text-title">Something went wrong</h1>
      <p role="alert" className="mt-4 max-w-md text-muted">
        This page could not be shown. Nothing was lost. Try again, and if it
        keeps happening come back a little later.
      </p>
      {error.digest ? (
        <p className="mt-3 font-mono text-sm text-muted">
          Reference: {error.digest}
        </p>
      ) : null}
      <Button className="mt-8" onClick={reset}>
        Try again
      </Button>
    </Container>
  );
}
