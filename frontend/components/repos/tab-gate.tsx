"use client";

import type { ReactNode } from "react";
import { Notice } from "@/components/ui/notice";
import { availability, type Section } from "@/lib/repos/availability";
import { useRepoContext } from "./repo-context";

/** Shows a section when the repository is ready for it, and otherwise says why not. */
export function TabGate({
  section,
  title,
  children,
}: {
  section: Section;
  title: string;
  children: ReactNode;
}) {
  const { repo } = useRepoContext();
  const result = availability(repo, section);

  if (result.available) return <>{children}</>;
  return (
    <section aria-labelledby="gate-heading" className="max-w-xl">
      <h2 id="gate-heading" className="font-heading text-section">
        {title}
      </h2>
      <Notice tone={result.tone} title={result.title} className="mt-4">
        {result.message}
      </Notice>
    </section>
  );
}
