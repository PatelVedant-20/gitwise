"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { SECTIONS } from "@/lib/repos/availability";

/** Route-link tabs. Every tab is a real link, so unavailable ones still explain themselves. */
export function RepoTabs({ repoId }: { repoId: number }) {
  const pathname = usePathname();
  const base = `/repos/${repoId}`;

  return (
    <nav aria-label="Repository sections" className="mt-8 border-b border-rule">
      <ul className="-mb-px flex gap-6 overflow-x-auto sm:gap-8">
        {SECTIONS.map((section) => {
          const href = `${base}${section.href}`;
          const current =
            section.href === "" ? pathname === base : pathname.startsWith(href);
          return (
            <li key={section.id} className="shrink-0">
              <Link
                href={href}
                aria-current={current ? "page" : undefined}
                className={
                  "block rounded-chip border-b-2 py-3 font-medium " +
                  (current
                    ? "border-ink text-ink"
                    : "border-transparent text-muted hover:text-ink")
                }
              >
                {section.label}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
