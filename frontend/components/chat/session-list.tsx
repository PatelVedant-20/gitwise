"use client";

import Link from "next/link";
import { Button, LinkButton } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { SectionLabel } from "@/components/ui/section-label";
import { LoadingRegion, Skeleton } from "@/components/ui/skeleton";
import { describeError } from "@/lib/api/error";
import { SESSION_PAGE_SIZE, useChatSessions } from "@/lib/chat/queries";
import { cn } from "@/lib/utils";

type Props = { repoId: number; activeId: number | null };

/** New chat, and the earlier conversations of this repository, most recent first. */
export function SessionList({ repoId, activeId }: Props) {
  const sessions = useChatSessions(repoId);
  const base = `/repos/${repoId}/chat`;
  const items = sessions.data?.items ?? [];

  return (
    <div>
      <LinkButton href={base} variant="secondary" className="w-full">
        New chat
      </LinkButton>

      <nav aria-label="Earlier chats" className="mt-8">
        <SectionLabel as="h2">Earlier chats</SectionLabel>
        {sessions.isPending ? (
          <LoadingRegion label="Loading earlier chats" className="mt-3">
            <Skeleton className="h-8 w-full" />
            <Skeleton className="mt-2 h-8 w-4/5" />
          </LoadingRegion>
        ) : sessions.isError ? (
          <Notice
            tone="bad"
            title="Could not load earlier chats"
            className="mt-3"
          >
            <p>{describeError(sessions.error)}</p>
            <Button
              variant="secondary"
              className="mt-2"
              pending={sessions.isFetching}
              pendingLabel="Retrying…"
              onClick={() => void sessions.refetch()}
            >
              Try again
            </Button>
          </Notice>
        ) : items.length === 0 ? (
          <p className="mt-3 text-sm text-muted">
            No earlier chats yet. Your questions are saved here.
          </p>
        ) : (
          <ul
            role="list"
            className="mt-2 max-h-56 overflow-y-auto lg:max-h-none"
          >
            {items.map((session) => {
              const active = session.id === activeId;
              return (
                <li key={session.id}>
                  <Link
                    href={`${base}?s=${session.id}`}
                    aria-current={active ? "page" : undefined}
                    title={session.title}
                    className={cn(
                      "block truncate border-l-[3px] py-2.5 pl-3 pr-2",
                      active
                        ? "border-ink bg-rule/40 font-medium"
                        : "border-transparent hover:bg-rule/25",
                    )}
                  >
                    {session.title}
                  </Link>
                </li>
              );
            })}
          </ul>
        )}
        {sessions.data && sessions.data.total > items.length ? (
          <p className="mt-3 text-sm text-muted">
            Showing the {SESSION_PAGE_SIZE} most recent of {sessions.data.total}{" "}
            chats.
          </p>
        ) : null}
      </nav>
    </div>
  );
}
