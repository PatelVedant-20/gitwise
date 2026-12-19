import type { Metadata } from "next";
import { AnalyzeForm } from "@/components/landing/analyze-form";
import { ExamplePanel } from "@/components/landing/example-panel";
import { HowItWorks } from "@/components/landing/how-it-works";
import { Container } from "@/components/layout/container";

export const metadata: Metadata = {
  title: {
    absolute: "GitWise · Questions about code, answered with line numbers",
  },
};

export default function Home() {
  return (
    <Container className="py-16 sm:py-24">
      <div className="grid gap-12 lg:grid-cols-[1fr_1.1fr] lg:gap-16">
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
          <AnalyzeForm />
        </div>
        <ExamplePanel />
      </div>
      <HowItWorks />
    </Container>
  );
}
