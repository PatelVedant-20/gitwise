"use client";

import { usePathname } from "next/navigation";
import { useEffect } from "react";
import type { RepoListItem } from "@/lib/api/types";
import { SECTIONS, sectionFromPath } from "@/lib/repos/availability";

/**
 * Sets the tab title to "owner/name — Section · GitWise" once the repository is known. The
 * server cannot look the name up (it has no token), so until then the page keeps its static
 * title, and it keeps it if loading fails. Nothing is focused or announced.
 *
 * Next writes its own static title on every navigation, so a change to the title element is
 * answered by putting ours back. When the person leaves, the title is only reset if it is
 * still ours, so the next page's own title is never overwritten.
 */
export function RepoTitle({
  repo,
}: {
  repo: Pick<RepoListItem, "id" | "owner" | "name">;
}) {
  const pathname = usePathname();
  const section = sectionFromPath(pathname, repo.id);
  const label = SECTIONS.find((s) => s.id === section)?.label ?? "Overview";
  const title = `${repo.owner}/${repo.name} — ${label} · GitWise`;

  useEffect(() => {
    const apply = () => {
      if (document.title !== title) document.title = title;
    };
    apply();
    const observer = new MutationObserver(apply);
    observer.observe(document.head, {
      childList: true,
      subtree: true,
      characterData: true,
    });
    return () => {
      observer.disconnect();
      if (document.title === title) document.title = `${label} · GitWise`;
    };
  }, [title, label]);

  return null;
}
