"use client";

import Link from "next/link";
import { use, type ReactNode } from "react";
import { Container } from "@/components/layout/container";
import { Button } from "@/components/ui/button";
import { LinkButton } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { LoadingRegion, Skeleton } from "@/components/ui/skeleton";
import { ApiError, describeError } from "@/lib/api/error";
import { useRepo } from "@/lib/repos/use-repo";
import { RepoProvider } from "./repo-context";
import { RepoHeader } from "./repo-header";
import { RepoTabs } from "./repo-tabs";
import { RepoTitle } from "./repo-title";

/** A route id such as "12". Anything else cannot be a repository. */
export function parseRepoId(value: string): number | null {
  return /^[1-9]\d{0,9}$/.test(value) ? Number(value) : null;
}

export function ShellSkeleton() {
  return (
    <Container>
      <LoadingRegion label="Loading the repository" className="pt-12">
        <Skeleton className="h-4 w-36" />
        <Skeleton className="mt-6 h-10 w-80" />
        <Skeleton className="mt-10 h-10 w-full max-w-md" />
        <Skeleton className="mt-10 h-40 w-full" />
      </LoadingRegion>
    </Container>
  );
}

function NotFound() {
  return (
    <Container className="py-16">
      <h1 className="font-heading text-title">Repository not found</h1>
      <p className="mt-4 max-w-md text-muted">
        It may have been removed from your list, or the address is wrong.
      </p>
      <LinkButton href="/repos" className="mt-8">
        Back to repositories
      </LinkButton>
    </Container>
  );
}

type Props = { id: string; children: ReactNode };

/** The layout every repository page shares: header, live status and the section tabs. */
export function RepoShell({ id, children }: Props) {
  const repoId = parseRepoId(id);
  const { data, error, isPending, isFetching, refetch, mode } = useRepo(repoId);

  if (repoId === null) return <NotFound />;
  if (isPending) return <ShellSkeleton />;
  if (error && !data) {
    if (error instanceof ApiError && error.isNotFound) return <NotFound />;
    return (
      <Container className="py-16">
        <h1 className="font-heading text-title">Repository</h1>
        <Notice
          tone="bad"
          title="Could not load this repository"
          className="mt-6"
        >
          <p>{describeError(error)}</p>
          <Button
            variant="secondary"
            className="mt-3"
            pending={isFetching}
            pendingLabel="Retrying…"
            onClick={() => void refetch()}
          >
            Try again
          </Button>
          <p className="mt-3">
            <Link href="/repos" className="underline underline-offset-4">
              Back to repositories
            </Link>
          </p>
        </Notice>
      </Container>
    );
  }
  if (!data) return <ShellSkeleton />;

  return (
    <RepoProvider value={{ repo: data, mode }}>
      <RepoTitle repo={data} />
      <Container>
        <RepoHeader repo={data} mode={mode} />
        <RepoTabs repoId={repoId} />
        <div className="py-10 sm:py-12">{children}</div>
      </Container>
    </RepoProvider>
  );
}

/** Reads the route's id (a promise in Next 16) and renders the shell. */
export function RepoRoute({
  params,
  children,
}: {
  params: Promise<{ id: string }>;
  children: ReactNode;
}) {
  const { id } = use(params);
  return <RepoShell id={id}>{children}</RepoShell>;
}
