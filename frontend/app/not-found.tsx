import type { Metadata } from "next";
import { Container } from "@/components/layout/container";
import { LinkButton } from "@/components/ui/button";

export const metadata: Metadata = { title: "Page not found" };

export default function NotFound() {
  return (
    <Container className="py-20">
      <p className="font-mono text-sm text-muted">404</p>
      <h1 className="mt-3 font-heading text-title">This page does not exist</h1>
      <p className="mt-4 max-w-md text-muted">
        The address may be mistyped, or the repository may have been removed
        from your list.
      </p>
      <LinkButton href="/" className="mt-8">
        Go to the start page
      </LinkButton>
    </Container>
  );
}
