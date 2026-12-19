"use client";

import Link from "next/link";
import { CodeBlock } from "@/components/ui/code-block";
import { LoadingRegion, Skeleton } from "@/components/ui/skeleton";
import { describeError } from "@/lib/api/error";
import { describeLines, lineHash, shortLines } from "@/lib/chat/citations";
import { sliceExcerpt } from "@/lib/chat/excerpt";
import { useFileContent } from "@/lib/chat/queries";
import type { CitationRef } from "./answer-text";

type Props = { id: string; repoId: number; citation: CitationRef };

/** The cited lines of the selected reference, with a link to open the file at those lines. */
export function CitationExcerpt({ id, repoId, citation }: Props) {
  const file = useFileContent(repoId, citation.path);
  const href = `/repos/${repoId}/files?path=${encodeURIComponent(citation.path)}${lineHash(citation.start, citation.end)}`;

  return (
    <div id={id} className="mt-6">
      <div className="mb-2 flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 font-mono text-sm text-muted">
        <span className="break-all">
          {citation.path} {shortLines(citation.start, citation.end)}
        </span>
        <Link
          href={href}
          className="inline-block rounded-chip py-1 underline underline-offset-4"
        >
          Open in files
        </Link>
      </div>
      {file.isPending ? (
        <LoadingRegion label={`Loading ${citation.path}`}>
          <Skeleton className="h-28 w-full" />
        </LoadingRegion>
      ) : file.isError ? (
        <p
          role="status"
          className="rounded-control border border-rule bg-code px-4 py-3 text-sm"
        >
          The cited code could not be loaded. {describeError(file.error)}
        </p>
      ) : (
        <Excerpt content={file.data.content} citation={citation} />
      )}
    </div>
  );
}

function Excerpt({
  content,
  citation,
}: {
  content: string;
  citation: CitationRef;
}) {
  const excerpt = sliceExcerpt(content, citation.start, citation.end);
  if (excerpt.kind === "outside") {
    return (
      <p
        role="status"
        className="rounded-control border border-rule bg-code px-4 py-3 text-sm"
      >
        {describeLines(citation.start, citation.end)} are beyond the part of
        this file that was loaded ({excerpt.fileLines} lines). Open the file to
        see more.
      </p>
    );
  }
  return (
    <>
      <CodeBlock
        code={excerpt.code}
        label={`${citation.path}, ${describeLines(excerpt.start, excerpt.shownEnd)}`}
        startLine={excerpt.start}
        highlight={{ start: excerpt.start, end: excerpt.shownEnd }}
      />
      {excerpt.capped ? (
        <p className="mt-2 text-sm text-muted">
          Showing the first {excerpt.shownEnd - excerpt.start + 1} of{" "}
          {excerpt.end - excerpt.start + 1} cited lines.
        </p>
      ) : null}
    </>
  );
}
