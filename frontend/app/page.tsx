import type { Metadata } from "next";
import { ExamplePanel } from "@/components/landing/example-panel";
import { HowItWorks } from "@/components/landing/how-it-works";
import { Container } from "@/components/layout/container";
import { LinkButton } from "@/components/ui/button";

export const metadata: Metadata = {
  title: {
    absolute: "GitWise · Questions about code, answered with line numbers",
  },
};

export default function Home() {
  return (
    <Container className="py-16 sm:py-24">
      <div className="grid grid-cols-1 gap-12 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)] lg:gap-16">
        <div>
          <p className="font-mono text-sm text-muted">
            Public GitHub repositories
          </p>
          <h1 className="mt-5 font-heading text-4xl sm:text-hero">
            Questions about code, answered with line numbers.
          </h1>
          <p className="mt-8 max-w-lg text-lg text-muted">
            GitWise reads a repository, then summarises it, maps its structure,
            flags risks and answers questions. Every answer points to the lines
            it relies on.
          </p>
          <div className="mt-10">
            <LinkButton href="/signin" size="form">
              Sign in to get started
            </LinkButton>
            <p className="mt-3 text-sm text-muted">
              Free to use. Public repositories only.
            </p>
          </div>
        </div>
        <ExamplePanel />
      </div>
      <HowItWorks />
    </Container>
  );
}
