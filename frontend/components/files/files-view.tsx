"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useId, useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { LoadingRegion, Skeleton } from "@/components/ui/skeleton";
import { useRepoContext } from "@/components/repos/repo-context";
import { ApiError, describeError } from "@/lib/api/error";
import { useFileContent } from "@/lib/chat/queries";
import { useExplain, explainErrorMessage } from "@/lib/files/explain";
import { clampRange, filePageHref, parseLineHash } from "@/lib/files/hash";
import { hashFor, selectLine } from "@/lib/files/lines";
import { useTree } from "@/lib/files/queries";
import { countFiles, filterTree } from "@/lib/files/tree";
import { setLocationHash, useLocationHash } from "@/lib/files/use-hash";
import { languageName } from "@/lib/repos/status";
import { AnswerText } from "@/components/chat/answer-text";
import { FileActions } from "./file-actions";
import { CodeViewer } from "./code-viewer";
import { FileTree } from "./file-tree";

export function FilesView() {
  const { repo } = useRepoContext();
  const router = useRouter();
  const path = useSearchParams().get("path");
  const hash = useLocationHash();
  const searchId = useId();
  const [query, setQuery] = useState("");

  const tree = useTree(repo.id);
  const file = useFileContent(repo.id, path);

  const shown = useMemo(
    () => (tree.data ? filterTree(tree.data.root, query) : null),
    [tree.data, query],
  );
  const matches = shown ? countFiles(shown) : 0;
  const searching = query.trim() !== "";

  const select = (next: string) =>
    router.push(filePageHref(repo.id, next), { scroll: false });

  return (
    <div className="grid grid-cols-1 gap-8 lg:grid-cols-[19rem_minmax(0,1fr)] lg:gap-0">
      <aside
        aria-label="File browser"
        className="lg:border-r lg:border-rule lg:pr-6"
      >
        <label htmlFor={searchId} className="sr-only">
          Search files
        </label>
        <input
          id={searchId}
          type="search"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Search files"
          autoComplete="off"
          spellCheck={false}
          className="h-11 w-full rounded-control border border-control bg-paper px-3 text-[15px] text-ink"
        />
        <p role="status" className="sr-only">
          {searching && tree.data
            ? `${matches} ${matches === 1 ? "file matches" : "files match"}`
            : ""}
        </p>

        <div className="mt-4 max-h-[50vh] overflow-y-auto lg:max-h-[70vh]">
          {tree.isPending ? (
            <LoadingRegion label="Loading files">
              {[70, 55, 80, 60, 45].map((w) => (
                <Skeleton key={w} className="mb-2 h-6" />
              ))}
            </LoadingRegion>
          ) : tree.isError ? (
            <Notice tone="bad" title="Could not load the files">
              <p>{describeError(tree.error)}</p>
              <Button
                variant="secondary"
                className="mt-3"
                pending={tree.isFetching}
                pendingLabel="Retrying…"
                onClick={() => void tree.refetch()}
              >
                Try again
              </Button>
            </Notice>
          ) : tree.data.file_count === 0 ? (
            <p className="text-sm text-muted">
              No readable files were found in this repository.
            </p>
          ) : matches === 0 ? (
            <p className="text-sm text-muted">
              No files match &ldquo;{query.trim()}&rdquo;.
            </p>
          ) : shown ? (
            <FileTree
              root={shown}
              selected={path}
              openAll={searching}
              label="Repository files"
              onSelect={select}
            />
          ) : null}
        </div>
      </aside>

      <section aria-label="File" className="min-w-0 lg:pl-10">
        {path === null ? (
          <p className="text-muted">Choose a file to read it here.</p>
        ) : (
          <FilePane repoId={repo.id} path={path} hash={hash} file={file} />
        )}
      </section>
    </div>
  );
}

type PaneProps = {
  repoId: number;
  path: string;
  hash: string;
  file: ReturnType<typeof useFileContent>;
};

function FilePane({ repoId, path, hash, file }: PaneProps) {
  const explain = useExplain(repoId, path);
  const header = (extra?: string) => (
    <div className="mb-4 flex flex-wrap items-baseline gap-x-4 gap-y-1">
      <h2 className="break-all font-mono text-lg font-medium">{path}</h2>
      {extra ? <span className="text-muted">{extra}</span> : null}
    </div>
  );

  if (file.isPending) {
    return (
      <div>
        {header()}
        <LoadingRegion label={`Loading ${path}`}>
          <Skeleton className="h-64 w-full" />
        </LoadingRegion>
      </div>
    );
  }
  if (file.isError) {
    const unavailable = file.error instanceof ApiError && file.error.isNotFound;
    return (
      <div>
        {header()}
        {unavailable ? (
          <Notice tone="info" title="This file is not available">
            It is not in the index. Binary files, and files over the size limit,
            are not read.
          </Notice>
        ) : (
          <Notice tone="bad" title="Could not load this file">
            <p>{describeError(file.error)}</p>
            <Button
              variant="secondary"
              className="mt-3"
              pending={file.isFetching}
              pendingLabel="Retrying…"
              onClick={() => void file.refetch()}
            >
              Try again
            </Button>
          </Notice>
        )}
      </div>
    );
  }

  const data = file.data;
  const lineCount = data.content === "" ? 0 : data.content.split("\n").length;
  const range = clampRange(parseLineHash(hash), lineCount);
  const meta = [
    data.language ? languageName(data.language) : null,
    `${data.loc.toLocaleString("en")} ${data.loc === 1 ? "line" : "lines"}`,
  ]
    .filter(Boolean)
    .join(", ");

  return (
    <div>
      {header(meta)}
      {data.truncated ? (
        <Notice
          tone="warn"
          title="Only the start of this file is shown"
          className="mb-4"
        >
          It is over the size limit, so the first{" "}
          {lineCount.toLocaleString("en")} lines are shown.
        </Notice>
      ) : null}
      {parseLineHash(hash) && !range ? (
        <p role="status" className="mb-3 text-sm text-muted">
          The linked lines are past the end of{" "}
          {data.truncated
            ? "the part of this file that was loaded"
            : "this file"}
          .
        </p>
      ) : null}
      {data.content === "" ? (
        <p className="text-muted">This file is empty.</p>
      ) : (
        <>
          <div className="mb-4">
            <FileActions
              range={range}
              totalLines={lineCount}
              onSelectRange={(next) =>
                setLocationHash(next ? hashFor(next) : "")
              }
              explain={{
                ask: explain.ask,
                loading: explain.loading,
                done: explain.data !== undefined,
              }}
            />
          </div>
          <CodeViewer
            code={data.content}
            label={path}
            highlight={range}
            scrollKey={`${path}${hash}`}
            onSelectLine={(line, extend) =>
              setLocationHash(hashFor(selectLine(range, line, extend)))
            }
          />
          <p className="mt-2 text-sm text-muted">
            Click a line number to select it, and Shift-click to select a range.
          </p>
          <Explanation explain={explain} />
        </>
      )}
    </div>
  );
}

function Explanation({ explain }: { explain: ReturnType<typeof useExplain> }) {
  return (
    <div className="mt-8">
      <p role="status" className="sr-only">
        {explain.data ? "Explanation ready." : ""}
      </p>
      {explain.loading ? (
        <LoadingRegion label="Explaining this file">
          <Skeleton className="h-5 w-full" />
          <Skeleton className="mt-3 h-5 w-4/5" />
        </LoadingRegion>
      ) : null}
      {explain.error && !explain.loading ? (
        <Notice tone="bad" title="Could not explain this file">
          <p>{explainErrorMessage(explain.error)}</p>
          <Button variant="secondary" className="mt-3" onClick={explain.ask}>
            Try again
          </Button>
        </Notice>
      ) : null}
      {explain.data ? (
        <section aria-labelledby="explain-heading">
          <h3 id="explain-heading" className="text-sm font-medium text-muted">
            AI explanation
          </h3>
          <AnswerText
            text={explain.data.explanation}
            interactive={false}
            activeKey={null}
            controls=""
            onActivate={() => undefined}
            className="mt-2 max-w-3xl"
          />
          <p className="mt-3 text-sm text-muted">
            {explain.data.cached ? "Saved from an earlier request. " : ""}
            Written by a model from this file&apos;s indexed text, so check it
            against the code.
          </p>
        </section>
      ) : null}
    </div>
  );
}
